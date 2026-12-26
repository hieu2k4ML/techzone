"""Lưu hội thoại, phiếu hỗ trợ và yêu cầu hoàn tiền.

- Có DATABASE_URL (PostgreSQL):
    * state của LangGraph (toàn bộ tin nhắn, customer_id...) lưu bằng PostgresSaver (bảng checkpoints, checkpoint_blobs, ...).
    * bảng `conversations` lưu thông tin tóm tắt để dashboard liệt kê nhanh mà không phải đọc từng checkpoint.
    * bảng `tickets`, `refund_requests` lưu phiếu và yêu cầu hoàn tiền (xem app/records.py).
- Không có DATABASE_URL: hội thoại lưu trong bộ nhớ (mất khi restart); phiếu/hoàn tiền lưu RAM + nhật ký JSONL ở data/runtime.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from functools import lru_cache
from typing import Protocol

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from app.analytics import AnalyticsRepo, MemoryAnalyticsRepo, PostgresAnalyticsRepo
from app.auth import MemoryStaffRepo, PostgresStaffRepo, StaffRepo
from app.config import get_settings
from app.customers import CustomerRepo, MemoryCustomerRepo, MemoryOrderRepo, OrderRepo, PostgresCustomerRepo, PostgresOrderRepo
from app.products import MemoryProductRepo, PostgresProductRepo, ProductRepo
from app.records import MemoryRecordRepo, PostgresRecordRepo, RecordRepo, run_ddl

log = logging.getLogger(__name__)

CONVERSATIONS_DDL = """
CREATE TABLE IF NOT EXISTS conversations (
    user_id        TEXT PRIMARY KEY,
    channel        TEXT NOT NULL DEFAULT 'web',
    customer_id    TEXT,
    last_message   TEXT,
    last_role      TEXT,
    message_count  INTEGER NOT NULL DEFAULT 0,
    escalated      BOOLEAN NOT NULL DEFAULT FALSE,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS conversations_updated_at_idx ON conversations (updated_at DESC);
-- mode: 'bot' (bot tự trả lời) | 'staff' (nhân viên đang tiếp quản, bot im lặng). ADD COLUMN IF NOT EXISTS cho DB tạo từ bản cũ
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'bot';
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS assigned_to TEXT;
"""


class ConversationIndex(Protocol):
    def touch(self, user_id: str, *, channel: str, customer_id: str | None, last_message: str, last_role: str,
              message_count: int, escalated: bool = False) -> None: ...
    def list(self, limit: int = 200) -> list[dict]: ...
    def get(self, user_id: str) -> dict | None: ...
    def count(self) -> int: ...


def _now() -> datetime:
    return datetime.now(timezone.utc)


class MemoryConversationIndex:
    def __init__(self) -> None:
        self._rows: dict[str, dict] = {}
        self._lock = threading.Lock()

    def touch(self, user_id, *, channel, customer_id, last_message, last_role, message_count, escalated=False):
        with self._lock:
            row = self._rows.get(user_id) or {"user_id": user_id, "created_at": _now(), "escalated": False,
                                               "mode": "bot", "assigned_to": None}
            row.update(channel=channel, customer_id=customer_id or row.get("customer_id"), last_message=last_message,
                       last_role=last_role, message_count=message_count, escalated=row["escalated"] or escalated, updated_at=_now())
            self._rows[user_id] = row

    def list(self, limit=200):
        return sorted(self._rows.values(), key=lambda r: r["updated_at"], reverse=True)[:limit]

    def get(self, user_id):
        return self._rows.get(user_id)

    def count(self):
        return len(self._rows)

    def set_mode(self, user_id, mode, assigned_to, clear_escalated=False):
        with self._lock:
            row = self._rows.get(user_id)
            if not row:
                return None
            row.update(mode=mode, assigned_to=assigned_to, updated_at=_now())
            if clear_escalated:
                row["escalated"] = False
            return row


class PostgresConversationIndex:
    def __init__(self, pool) -> None:
        self.pool = pool
        with pool.connection() as conn:
            run_ddl(conn, CONVERSATIONS_DDL)

    def touch(self, user_id, *, channel, customer_id, last_message, last_role, message_count, escalated=False):
        with self.pool.connection() as conn:
            conn.execute(
                """
                INSERT INTO conversations (user_id, channel, customer_id, last_message, last_role, message_count, escalated)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (user_id) DO UPDATE SET
                    channel = EXCLUDED.channel,
                    customer_id = COALESCE(EXCLUDED.customer_id, conversations.customer_id),
                    last_message = EXCLUDED.last_message,
                    last_role = EXCLUDED.last_role,
                    message_count = EXCLUDED.message_count,
                    escalated = conversations.escalated OR EXCLUDED.escalated,
                    updated_at = now()
                """,
                (user_id, channel, customer_id, last_message, last_role, message_count, escalated),
            )

    def list(self, limit=200):
        with self.pool.connection() as conn:
            return conn.execute("SELECT * FROM conversations ORDER BY updated_at DESC LIMIT %s", (limit,)).fetchall()

    def get(self, user_id):
        with self.pool.connection() as conn:
            return conn.execute("SELECT * FROM conversations WHERE user_id = %s", (user_id,)).fetchone()

    def count(self):
        with self.pool.connection() as conn:
            return conn.execute("SELECT count(*) AS n FROM conversations").fetchone()["n"]

    def set_mode(self, user_id, mode, assigned_to, clear_escalated=False):
        """clear_escalated: hết cần người hỗ trợ (trả lại cho bot / khách huỷ gặp nhân viên)."""
        with self.pool.connection() as conn:
            return conn.execute("UPDATE conversations SET mode = %s, assigned_to = %s, updated_at = now(), "
                                "escalated = escalated AND NOT %s WHERE user_id = %s RETURNING *",
                                (mode, assigned_to, clear_escalated, user_id)).fetchone()


class Persistence:
    def __init__(self, checkpointer: BaseCheckpointSaver, conversations: ConversationIndex,
                 tickets: RecordRepo, refunds: RecordRepo, staff: StaffRepo, analytics: AnalyticsRepo,
                 customers: CustomerRepo, orders: OrderRepo, pool=None, records=None, products: ProductRepo | None = None) -> None:
        self.checkpointer, self.conversations, self.pool = checkpointer, conversations, pool
        self.tickets, self.refunds = tickets, refunds
        self.staff, self.analytics = staff, analytics
        self.customers, self.orders = customers, orders
        self.products: ProductRepo = products or MemoryProductRepo()
        # Kho của các workflow mới: cùng kiểu RecordRepo với phiếu/hoàn tiền (PostgreSQL hoặc RAM + JSONL)
        records = records or {}
        self.actions: RecordRepo = records["action_requests"]
        self.cases: RecordRepo = records["cases"]
        self.alerts: RecordRepo = records["alerts"]
        self.gaps: RecordRepo = records["knowledge_gaps"]
        self.ops_runs: RecordRepo = records["ops_runs"]
        self.evidence: RecordRepo = records["evidence"]
        self.audit: RecordRepo = records["audit_log"]
        self.recons: RecordRepo = records["payment_reconciliations"]

    @property
    def backend(self) -> str:
        return "postgres" if self.pool else "memory"

    def close(self) -> None:
        if self.pool:
            self.pool.close()


def connect_postgres(url: str) -> Persistence:
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    # PostgresSaver yêu cầu autocommit + dict_row; prepare_threshold=0 để chạy được sau PgBouncer
    pool = ConnectionPool(url, min_size=1, max_size=10, open=False, timeout=10,
                          kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})
    try:
        pool.open(wait=True, timeout=10)
    except Exception as e:
        pool.close()
        host = url.split("@")[-1]  # không in mật khẩu
        raise RuntimeError(f"Không kết nối được PostgreSQL tại {host}. Chạy `docker compose up -d`, "
                           "hoặc để trống DATABASE_URL trong .env để lưu hội thoại trong bộ nhớ.") from e
    if get_settings().db_schema_mode == "migrations":  # schema do Alembic quản lý: DB phải ở revision mới nhất
        from app.schema import check_current
        try:
            check_current(pool)
        except Exception:
            pool.close()
            raise
    saver = PostgresSaver(pool)
    saver.setup()  # tạo/migrate bảng checkpoint (LangGraph tự quản lý migration của nó)
    records = {k: PostgresRecordRepo(k, pool) for k in WORKFLOW_KINDS}
    return Persistence(saver, PostgresConversationIndex(pool), PostgresRecordRepo("tickets", pool),
                       PostgresRecordRepo("refund_requests", pool), PostgresStaffRepo(pool), PostgresAnalyticsRepo(pool),
                       PostgresCustomerRepo(pool), PostgresOrderRepo(pool), pool, records, PostgresProductRepo(pool))


WORKFLOW_KINDS = ("action_requests", "cases", "alerts", "knowledge_gaps", "ops_runs", "evidence", "audit_log", "payment_reconciliations")


@lru_cache
def get_persistence() -> Persistence:
    url = get_settings().database_url
    if url:
        p = connect_postgres(url)
        log.info("Lưu hội thoại vào PostgreSQL")
        return p
    log.warning("Chưa đặt DATABASE_URL: hội thoại lưu trong bộ nhớ và sẽ mất khi khởi động lại")
    runtime = get_settings().runtime_dir
    records = {k: MemoryRecordRepo(k, runtime) for k in WORKFLOW_KINDS}
    return Persistence(InMemorySaver(), MemoryConversationIndex(), MemoryRecordRepo("tickets", runtime),
                       MemoryRecordRepo("refund_requests", runtime), MemoryStaffRepo(), MemoryAnalyticsRepo(),
                       MemoryCustomerRepo(), MemoryOrderRepo(), records=records)
