"""Khách hàng (tài khoản tự đăng ký) và đơn hàng thật, lưu PostgreSQL (hoặc bộ nhớ khi không có DATABASE_URL).

- Khách: mã C00001..., SĐT duy nhất (dùng xác thực khi tra đơn và liên kết Telegram), email tuỳ chọn, mật khẩu băm scrypt.
- Đơn: mã DH10001..., do nhân viên tạo trong dashboard; cấu trúc giữ như cũ (items, total, tracking_events...) để các
  tool tra đơn / hoàn tiền dùng tiếp. Toàn bộ đơn lưu trong cột data JSONB, các cột hay lọc (customer_id, status) tách riêng.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any, Protocol

from app.records import run_ddl


def _public(row: dict | None) -> dict | None:
    return {k: v for k, v in row.items() if k != "password_hash"} if row else None


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ khách hàng
class CustomerRepo(Protocol):
    def get(self, customer_id: str) -> dict | None: ...
    def by_phone(self, phone: str) -> dict | None: ...
    def by_email(self, email: str) -> dict | None: ...
    def create(self, name: str, phone: str, email: str | None, password_hash: str) -> dict: ...
    def update(self, customer_id: str, changes: dict) -> dict | None: ...
    def list(self, limit: int = 500) -> list[dict]: ...


class MemoryCustomerRepo:
    def __init__(self) -> None:
        self._rows: dict[str, dict] = {}
        self._seq = 0
        self._lock = threading.Lock()

    def get(self, customer_id):
        r = self._rows.get(customer_id)
        return dict(r) if r else None

    def by_phone(self, phone):
        return next((dict(r) for r in self._rows.values() if r["phone"] == phone), None)

    def by_email(self, email):
        e = email.lower()
        return next((dict(r) for r in self._rows.values() if (r.get("email") or "").lower() == e), None)

    def create(self, name, phone, email, password_hash, customer_id: str | None = None):
        with self._lock:
            if any(r["phone"] == phone for r in self._rows.values()):
                raise ValueError("Số điện thoại đã được đăng ký")
            if email and any((r.get("email") or "").lower() == email.lower() for r in self._rows.values()):
                raise ValueError("Email đã được đăng ký")
            if not customer_id:
                self._seq += 1
                customer_id = f"C{self._seq:05d}"
            row = {"customer_id": customer_id, "name": name, "phone": phone, "email": email, "password_hash": password_hash,
                   "created_at": _now()}
            self._rows[customer_id] = row
            return _public(row)

    def update(self, customer_id, changes):
        with self._lock:
            r = self._rows.get(customer_id)
            if not r:
                return None
            r.update(changes)
            return _public(r)

    def list(self, limit=500):
        return [_public(r) for r in sorted(self._rows.values(), key=lambda r: r["created_at"], reverse=True)[:limit]]


class PostgresCustomerRepo:
    DDL = """
    CREATE SEQUENCE IF NOT EXISTS customers_seq;
    CREATE TABLE IF NOT EXISTS customers (
        customer_id    TEXT PRIMARY KEY,
        name           TEXT NOT NULL,
        phone          TEXT NOT NULL UNIQUE,
        email          TEXT,
        password_hash  TEXT NOT NULL,
        created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE UNIQUE INDEX IF NOT EXISTS customers_email_uq ON customers (lower(email)) WHERE email IS NOT NULL
    """

    def __init__(self, pool) -> None:
        self.pool = pool
        with pool.connection() as conn:
            run_ddl(conn, self.DDL)

    def _one(self, sql, params):
        with self.pool.connection() as conn:
            return conn.execute(sql, params).fetchone()

    def get(self, customer_id):
        return self._one("SELECT * FROM customers WHERE customer_id = %s", (customer_id,))

    def by_phone(self, phone):
        return self._one("SELECT * FROM customers WHERE phone = %s", (phone,))

    def by_email(self, email):
        return self._one("SELECT * FROM customers WHERE lower(email) = lower(%s)", (email,))

    def create(self, name, phone, email, password_hash, customer_id: str | None = None):
        from psycopg.errors import UniqueViolation
        try:
            with self.pool.connection() as conn:
                if not customer_id:
                    n = conn.execute("SELECT nextval('customers_seq') AS n").fetchone()["n"]
                    customer_id = f"C{n:05d}"
                row = conn.execute("INSERT INTO customers (customer_id, name, phone, email, password_hash) VALUES (%s, %s, %s, %s, %s) "
                                   "RETURNING *", (customer_id, name, phone, email, password_hash)).fetchone()
        except UniqueViolation as e:
            raise ValueError("Email đã được đăng ký" if "email" in str(e) else "Số điện thoại đã được đăng ký") from None
        return _public(row)

    def update(self, customer_id, changes):
        allowed = {k: v for k, v in changes.items() if k in ("name", "email", "password_hash")}
        if not allowed:
            return _public(self.get(customer_id))
        sets = ", ".join(f"{k} = %s" for k in allowed)
        return _public(self._one(f"UPDATE customers SET {sets} WHERE customer_id = %s RETURNING *", (*allowed.values(), customer_id)))

    def list(self, limit=500):
        with self.pool.connection() as conn:
            return [_public(r) for r in conn.execute("SELECT * FROM customers ORDER BY created_at DESC LIMIT %s", (limit,)).fetchall()]


# ------------------------------------------------------------------ đơn hàng
class OrderRepo(Protocol):
    def get(self, order_id: str) -> dict | None: ...
    def by_customer(self, customer_id: str, limit: int = 50) -> list[dict]: ...
    def create(self, order: dict) -> dict: ...
    def update(self, order_id: str, changes: dict) -> dict | None: ...
    def update_if(self, order_id: str, field: str, expected: str, changes: dict) -> dict | None: ...
    def list(self, limit: int = 500) -> list[dict]: ...


class MemoryOrderRepo:
    def __init__(self) -> None:
        self._rows: dict[str, dict] = {}
        self._seq = 10000
        self._lock = threading.Lock()

    def get(self, order_id):
        r = self._rows.get(order_id)
        return dict(r) if r else None

    def by_customer(self, customer_id, limit=50):
        rows = [dict(r) for r in self._rows.values() if r["customer_id"] == customer_id]
        return sorted(rows, key=lambda o: o["created_at"], reverse=True)[:limit]

    def create(self, order):
        with self._lock:
            if not order.get("order_id"):
                self._seq += 1
                order["order_id"] = f"DH{self._seq}"
            self._rows[order["order_id"]] = dict(order)
            return dict(order)

    def update(self, order_id, changes):
        with self._lock:
            r = self._rows.get(order_id)
            if not r:
                return None
            r.update(changes)
            return dict(r)

    def update_if(self, order_id, field, expected, changes):
        """Cập nhật chỉ khi data[field] == expected (đổi trạng thái thanh toán đúng một lần). None nếu không khớp."""
        with self._lock:
            r = self._rows.get(order_id)
            if not r or r.get(field) != expected:
                return None
            r.update(changes)
            return dict(r)

    def list(self, limit=500):
        return sorted((dict(r) for r in self._rows.values()), key=lambda o: o["created_at"], reverse=True)[:limit]


class PostgresOrderRepo:
    DDL = """
    CREATE SEQUENCE IF NOT EXISTS orders_seq START 10001;
    CREATE TABLE IF NOT EXISTS orders (
        order_id     TEXT PRIMARY KEY,
        customer_id  TEXT NOT NULL REFERENCES customers (customer_id),
        status       TEXT NOT NULL,
        created_at   TEXT NOT NULL,
        data         JSONB NOT NULL,
        updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS orders_customer_idx ON orders (customer_id, created_at DESC)
    """

    def __init__(self, pool) -> None:
        self.pool = pool
        with pool.connection() as conn:
            run_ddl(conn, self.DDL)

    @staticmethod
    def _jsonb(d: dict) -> Any:
        import json

        from psycopg.types.json import Jsonb
        return Jsonb(json.loads(json.dumps(d, ensure_ascii=False, default=str)))

    def get(self, order_id):
        with self.pool.connection() as conn:
            row = conn.execute("SELECT data FROM orders WHERE order_id = %s", (order_id,)).fetchone()
        return row["data"] if row else None

    def by_customer(self, customer_id, limit=50):
        with self.pool.connection() as conn:
            return [r["data"] for r in conn.execute("SELECT data FROM orders WHERE customer_id = %s ORDER BY created_at DESC LIMIT %s",
                                                    (customer_id, limit)).fetchall()]

    def create(self, order):
        with self.pool.connection() as conn:
            if not order.get("order_id"):
                n = conn.execute("SELECT nextval('orders_seq') AS n").fetchone()["n"]
                order["order_id"] = f"DH{n}"
            conn.execute("INSERT INTO orders (order_id, customer_id, status, created_at, data) VALUES (%s, %s, %s, %s, %s)",
                         (order["order_id"], order["customer_id"], order["status"], order["created_at"], self._jsonb(order)))
        return order

    def update(self, order_id, changes):
        with self.pool.connection() as conn:
            row = conn.execute("UPDATE orders SET data = data || %s, status = COALESCE(%s, status), updated_at = now() "
                               "WHERE order_id = %s RETURNING data", (self._jsonb(changes), changes.get("status"), order_id)).fetchone()
        return row["data"] if row else None

    def update_if(self, order_id, field, expected, changes):
        """Cập nhật chỉ khi data->>field = expected, trong một câu UPDATE (an toàn khi nhiều worker / IPN đến cùng lúc)."""
        with self.pool.connection() as conn:
            row = conn.execute("UPDATE orders SET data = data || %s, status = COALESCE(%s, status), updated_at = now() "
                               "WHERE order_id = %s AND data->>%s = %s RETURNING data",
                               (self._jsonb(changes), changes.get("status"), order_id, field, expected)).fetchone()
        return row["data"] if row else None

    def list(self, limit=500):
        with self.pool.connection() as conn:
            return [r["data"] for r in conn.execute("SELECT data FROM orders ORDER BY created_at DESC LIMIT %s", (limit,)).fetchall()]
