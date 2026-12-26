"""Giao dịch thanh toán online: mỗi lần khách bấm "Thanh toán" là một giao dịch (txn_ref) riêng.

Một đơn có thể có nhiều giao dịch (thanh toán lại sau khi link hết hạn, đổi VNPay sang MoMo). Chuyển trạng thái giao dịch
là cập nhật có điều kiện, nên IPN và trang return đến cùng lúc (hoặc VNPay gửi IPN nhiều lần) chỉ được xử lý một lần.

Cột đối soát (revision 0003): gateway_created (vnp_CreateDate, querydr phải gửi lại), checked_at / check_count / check_state
(lần cuối hỏi trạng thái ở cổng và kết quả).
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any

from app.records import run_ddl

# Trạng thái được phép chuyển: pending -> paid | failed; failed -> paid (cổng báo lỗi rồi lại báo thành công: tiền đã trừ thì phải ghi nhận)
SETTLE_FROM = {"paid": ("pending", "failed"), "failed": ("pending",)}


def _iso(v: Any) -> Any:
    return v.isoformat(timespec="seconds") if isinstance(v, datetime) else v


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


class MemoryPaymentRepo:
    def __init__(self) -> None:
        self._rows: dict[str, dict] = {}
        self._lock = threading.Lock()

    def create(self, row: dict) -> dict:
        with self._lock:
            if row["txn_ref"] in self._rows:
                raise ValueError("Trùng mã giao dịch")
            self._rows[row["txn_ref"]] = {"settled_at": None, "provider_txn_id": None, "result_code": None, "message": None,
                                          "raw": {}, "gateway_created": None, "checked_at": None, "check_count": 0,
                                          "check_state": None, **{k: _iso(v) for k, v in row.items()},
                                          "created_at": _iso(row.get("created_at") or now_utc())}
            return dict(self._rows[row["txn_ref"]])

    def get(self, txn_ref: str) -> dict | None:
        r = self._rows.get(txn_ref)
        return dict(r) if r else None

    def by_order(self, order_id: str) -> list[dict]:
        rows = [dict(r) for r in self._rows.values() if r["order_id"] == order_id]
        return sorted(rows, key=lambda r: r["created_at"], reverse=True)

    def settle(self, txn_ref: str, status: str, changes: dict) -> dict | None:
        with self._lock:
            r = self._rows.get(txn_ref)
            if not r or r["status"] not in SETTLE_FROM[status]:
                return None
            r.update(changes, status=status, settled_at=_iso(now_utc()))
            return dict(r)

    def note(self, txn_ref: str, message: str) -> None:
        with self._lock:
            if txn_ref in self._rows:
                self._rows[txn_ref]["message"] = message

    def mark_checked(self, txn_ref: str, state: str) -> None:
        with self._lock:
            if r := self._rows.get(txn_ref):
                r.update(checked_at=_iso(now_utc()), check_count=(r.get("check_count") or 0) + 1, check_state=state)

    def due_for_check(self, *, older_than: datetime, checked_before: datetime, limit: int = 50) -> list[dict]:
        rows = [dict(r) for r in self._rows.values() if r["status"] == "pending" and r["created_at"] <= _iso(older_than)
                and (r.get("checked_at") is None or r["checked_at"] <= _iso(checked_before))]
        return sorted(rows, key=lambda r: r["created_at"])[:limit]

    def between(self, start: datetime, end: datetime) -> list[dict]:
        rows = [dict(r) for r in self._rows.values() if _iso(start) <= r["created_at"] < _iso(end)]
        return sorted(rows, key=lambda r: r["created_at"])


class PostgresPaymentRepo:
    DDL = """
    CREATE TABLE IF NOT EXISTS payments (
        txn_ref          TEXT PRIMARY KEY,
        order_id         TEXT NOT NULL,
        customer_id      TEXT NOT NULL,
        provider         TEXT NOT NULL,
        amount           BIGINT NOT NULL,
        status           TEXT NOT NULL,
        sandbox          BOOLEAN NOT NULL DEFAULT false,
        created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
        expires_at       TIMESTAMPTZ NOT NULL,
        settled_at       TIMESTAMPTZ,
        provider_txn_id  TEXT,
        result_code      TEXT,
        message          TEXT,
        raw              JSONB NOT NULL DEFAULT '{}'
    );
    CREATE INDEX IF NOT EXISTS payments_order_idx ON payments (order_id, created_at DESC)
    """
    # Revision 0003_payment_reconcile (DDL baseline ở trên giữ nguyên, phần thêm sau nằm riêng)
    DDL_RECONCILE = """
    ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway_created TEXT;
    ALTER TABLE payments ADD COLUMN IF NOT EXISTS checked_at TIMESTAMPTZ;
    ALTER TABLE payments ADD COLUMN IF NOT EXISTS check_count INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE payments ADD COLUMN IF NOT EXISTS check_state TEXT;
    CREATE INDEX IF NOT EXISTS payments_pending_idx ON payments (created_at) WHERE status = 'pending';
    CREATE INDEX IF NOT EXISTS payments_created_idx ON payments (created_at)
    """
    COLS = ("txn_ref", "order_id", "customer_id", "provider", "amount", "status", "sandbox", "expires_at", "gateway_created")

    def __init__(self, pool) -> None:
        self.pool = pool
        with pool.connection() as conn:
            run_ddl(conn, self.DDL)
            run_ddl(conn, self.DDL_RECONCILE)

    @staticmethod
    def _out(row: dict | None) -> dict | None:
        return {k: _iso(v) for k, v in row.items()} if row else None

    def create(self, row: dict) -> dict:
        cols = ", ".join(self.COLS)
        with self.pool.connection() as conn:
            r = conn.execute(f"INSERT INTO payments ({cols}) VALUES ({', '.join(['%s'] * len(self.COLS))}) RETURNING *",
                             tuple(row.get(c) for c in self.COLS)).fetchone()
        return self._out(r)

    def get(self, txn_ref: str) -> dict | None:
        with self.pool.connection() as conn:
            return self._out(conn.execute("SELECT * FROM payments WHERE txn_ref = %s", (txn_ref,)).fetchone())

    def by_order(self, order_id: str) -> list[dict]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT * FROM payments WHERE order_id = %s ORDER BY created_at DESC", (order_id,)).fetchall()
        return [self._out(r) for r in rows]

    def settle(self, txn_ref: str, status: str, changes: dict) -> dict | None:
        from psycopg.types.json import Jsonb
        with self.pool.connection() as conn:
            r = conn.execute(
                "UPDATE payments SET status = %s, settled_at = now(), provider_txn_id = %s, result_code = %s, message = %s, raw = %s "
                "WHERE txn_ref = %s AND status = ANY(%s) RETURNING *",
                (status, changes.get("provider_txn_id"), changes.get("result_code"), changes.get("message"),
                 Jsonb(changes.get("raw") or {}), txn_ref, list(SETTLE_FROM[status]))).fetchone()
        return self._out(r)

    def note(self, txn_ref: str, message: str) -> None:
        with self.pool.connection() as conn:
            conn.execute("UPDATE payments SET message = %s WHERE txn_ref = %s", (message, txn_ref))

    def mark_checked(self, txn_ref: str, state: str) -> None:
        with self.pool.connection() as conn:
            conn.execute("UPDATE payments SET checked_at = now(), check_count = check_count + 1, check_state = %s WHERE txn_ref = %s",
                         (state, txn_ref))

    def due_for_check(self, *, older_than: datetime, checked_before: datetime, limit: int = 50) -> list[dict]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM payments WHERE status = 'pending' AND created_at <= %s "
                "AND (checked_at IS NULL OR checked_at <= %s) ORDER BY created_at LIMIT %s",
                (older_than, checked_before, limit)).fetchall()
        return [self._out(r) for r in rows]

    def between(self, start: datetime, end: datetime) -> list[dict]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT * FROM payments WHERE created_at >= %s AND created_at < %s ORDER BY created_at",
                                (start, end)).fetchall()
        return [self._out(r) for r in rows]
