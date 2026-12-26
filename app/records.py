"""Kho phiếu hỗ trợ (tickets) và yêu cầu hoàn tiền (refund_requests).

- PostgreSQL: mỗi loại một bảng; cột hay lọc (status, customer_id, created_at) tách riêng, toàn bộ bản ghi nằm trong `data` JSONB.
  Mã (TK00001, RF00001) sinh từ SEQUENCE nên không trùng kể cả khi chạy nhiều tiến trình.
- Bộ nhớ: giữ trong RAM và ghi nhật ký JSONL ở data/runtime; khi khởi động đọc lại nhật ký nên không mất dữ liệu.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any, Protocol


class RecordRepo(Protocol):
    id_field: str

    def add(self, record: dict) -> dict: ...
    def get(self, record_id: str) -> dict | None: ...
    def update(self, record_id: str, changes: dict, *, expect_status: str | None = None) -> dict | None: ...
    def list(self, limit: int = 500) -> list[dict]: ...
    def count_by_status(self) -> dict[str, int]: ...


KINDS = {  # kind -> (cột mã, tiền tố)
    "tickets": ("ticket_id", "TK"),
    "refund_requests": ("request_id", "RF"),
    "action_requests": ("action_id", "AR"),   # Action Gateway: yêu cầu thao tác + phê duyệt + nhật ký (app/actions.py)
    "cases": ("case_id", "CS"),               # ca xử lý tự động (app/workflows/case_resolution.py)
    "alerts": ("alert_id", "PA"),             # cảnh báo chủ động (app/workflows/proactive.py)
    "knowledge_gaps": ("gap_id", "KG"),       # lỗ hổng tri thức (app/workflows/knowledge_gaps.py)
    "ops_runs": ("run_id", "OP"),             # nhật ký Supervisor vận hành (app/workflows/ops.py)
    "evidence": ("evidence_id", "EV"),        # bằng chứng ảnh / video khách gửi (app/evidence/)
    "audit_log": ("audit_id", "AU"),          # nhật ký bảo mật: đăng nhập, quản lý nhân viên, thao tác quản trị, bị từ chối quyền (app/audit.py)
    "payment_reconciliations": ("recon_id", "RC"),  # báo cáo đối soát thanh toán theo ngày (app/payments/reconcile.py, revision 0003)
}
# Các kho có trong revision 0001_baseline. Kho thêm sau này đi qua revision Alembic riêng (vd. audit_log: 0002).
BASELINE_KINDS = ("tickets", "refund_requests", "action_requests", "cases", "alerts", "knowledge_gaps", "ops_runs", "evidence")


def split_ddl(sql: str) -> list[str]:
    """Tách khối DDL thành từng câu (bỏ dòng chú thích: có thể chứa ';')."""
    sql = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    return [stmt.strip() for stmt in sql.split(";") if stmt.strip()]


def run_ddl(conn, sql: str) -> None:
    """Chạy từng câu một: psycopg không cho nhiều câu lệnh trong một execute (prepared statement).

    DB_SCHEMA_MODE=migrations: KHÔNG làm gì. Schema chỉ đổi qua Alembic (migrations/), server kiểm tra DB đã ở revision mới
    nhất lúc khởi động (app/schema.py). Mặc định "auto": repo tự tạo bảng còn thiếu như trước (tiện cho máy dev / test)."""
    from app.config import get_settings
    if get_settings().db_schema_mode == "migrations":
        return
    for stmt in split_ddl(sql):
        conn.execute(stmt)


def record_ddl(kind: str) -> str:
    """DDL của một kho bản ghi (phiếu, hoàn tiền, ca, cảnh báo, bằng chứng...): cột tìm kiếm + toàn bộ bản ghi ở JSONB."""
    t, idf = kind, KINDS[kind][0]
    return f"""
        CREATE SEQUENCE IF NOT EXISTS {t}_seq;
        CREATE TABLE IF NOT EXISTS {t} (
            {idf}        TEXT PRIMARY KEY,
            status       TEXT NOT NULL,
            customer_id  TEXT,
            created_at   TEXT NOT NULL,
            data         JSONB NOT NULL,
            updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS {t}_status_idx ON {t} (status);
        CREATE INDEX IF NOT EXISTS {t}_created_at_idx ON {t} (created_at DESC);
    """


def _fmt(prefix: str, n: int) -> str:
    return f"{prefix}{n:05d}"


# ------------------------------------------------------------------ bộ nhớ (+ nhật ký JSONL)
class MemoryRecordRepo:
    def __init__(self, kind: str, log_dir: Path | None = None) -> None:
        self.id_field, self.prefix = KINDS[kind]
        self._rows: dict[str, dict] = {}
        self._seq = 0
        self._lock = threading.Lock()
        self._log = (log_dir / f"{kind}.jsonl") if log_dir else None
        if self._log:
            log_dir.mkdir(parents=True, exist_ok=True)
            self._replay()

    def _replay(self) -> None:
        if not self._log.exists():
            return
        for line in self._log.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if "update" in rec:
                rid = rec.pop("update")
                if rid in self._rows:
                    self._rows[rid].update(rec)
            elif self.id_field in rec:
                self._rows[rec[self.id_field]] = rec
                m = re.fullmatch(rf"{self.prefix}(\d+)", rec[self.id_field])
                if m:
                    self._seq = max(self._seq, int(m.group(1)))

    def _write(self, rec: dict) -> None:
        if self._log:
            with self._log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")

    def add(self, record):
        with self._lock:
            self._seq += 1
            record[self.id_field] = _fmt(self.prefix, self._seq)
            self._rows[record[self.id_field]] = record
            self._write(record)
        return dict(record)

    def get(self, record_id):
        r = self._rows.get(record_id)
        return dict(r) if r else None

    def update(self, record_id, changes, *, expect_status=None):
        with self._lock:
            r = self._rows.get(record_id)
            if not r or (expect_status is not None and r.get("status") != expect_status):
                return None
            r.update(changes)
            self._write({"update": record_id, **changes})
            return dict(r)

    def list(self, limit=500):
        rows = sorted(self._rows.values(), key=lambda r: (r.get("created_at", ""), r[self.id_field]), reverse=True)
        return [dict(r) for r in rows[:limit]]

    def count_by_status(self):
        out: dict[str, int] = {}
        for r in self._rows.values():
            out[r.get("status", "")] = out.get(r.get("status", ""), 0) + 1
        return out


# ------------------------------------------------------------------ PostgreSQL
class PostgresRecordRepo:
    def __init__(self, kind: str, pool) -> None:
        self.table = kind
        self.id_field, self.prefix = KINDS[kind]
        self.pool = pool
        with pool.connection() as conn:
            run_ddl(conn, record_ddl(kind))

    @staticmethod
    def _jsonb(d: dict):
        from psycopg.types.json import Jsonb
        return Jsonb(json.loads(json.dumps(d, ensure_ascii=False, default=str)))

    def add(self, record):
        t, idf = self.table, self.id_field
        with self.pool.connection() as conn:
            n = conn.execute(f"SELECT nextval('{t}_seq') AS n").fetchone()["n"]
            record[idf] = _fmt(self.prefix, n)
            conn.execute(
                f"INSERT INTO {t} ({idf}, status, customer_id, created_at, data) VALUES (%s, %s, %s, %s, %s)",
                (record[idf], record.get("status", ""), record.get("customer_id"), str(record.get("created_at", "")), self._jsonb(record)),
            )
        return dict(record)

    def get(self, record_id):
        with self.pool.connection() as conn:
            row = conn.execute(f"SELECT data FROM {self.table} WHERE {self.id_field} = %s", (record_id,)).fetchone()
        return row["data"] if row else None

    def update(self, record_id, changes, *, expect_status=None):
        sql = (f"UPDATE {self.table} SET data = data || %s, status = COALESCE(%s, status), updated_at = now() "
               f"WHERE {self.id_field} = %s" + (" AND status = %s" if expect_status is not None else "") + " RETURNING data")
        params: list[Any] = [self._jsonb(changes), changes.get("status"), record_id]
        if expect_status is not None:
            params.append(expect_status)
        with self.pool.connection() as conn:
            row = conn.execute(sql, params).fetchone()
        return row["data"] if row else None

    def list(self, limit=500):
        with self.pool.connection() as conn:
            rows = conn.execute(f"SELECT data FROM {self.table} ORDER BY created_at DESC, {self.id_field} DESC LIMIT %s",
                                (limit,)).fetchall()
        return [r["data"] for r in rows]

    def count_by_status(self):
        with self.pool.connection() as conn:
            rows = conn.execute(f"SELECT status, count(*) AS n FROM {self.table} GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}
