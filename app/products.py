"""Danh mục sản phẩm: PostgreSQL (bảng products) hoặc bộ nhớ khi không có DATABASE_URL.

- Lần đầu chạy (bảng rỗng) nạp từ data/products.json; sau đó quản lý trong dashboard (tab Sản phẩm).
- Sản phẩm ngừng bán: active = false (không xoá, vì đơn cũ vẫn tham chiếu SKU). Bot chỉ thấy sản phẩm đang bán.
- Cấu trúc bản ghi giữ như JSON cũ: sku, name, category, brand, price, specs{}, warranty_months, stock{thành phố: số}, description.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from typing import Any, Protocol

from app.records import run_ddl

FIELDS = ("name", "category", "brand", "price", "specs", "warranty_months", "stock", "description", "active")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def seed_products() -> list[dict]:
    from app.config import get_settings
    path = get_settings().data_dir / "products.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


class ProductRepo(Protocol):
    def get(self, sku: str) -> dict | None: ...
    def list(self, include_inactive: bool = False) -> list[dict]: ...
    def create(self, product: dict, by: str | None = None) -> dict: ...
    def update(self, sku: str, changes: dict, by: str | None = None) -> dict | None: ...
    def version(self) -> str: ...


class MemoryProductRepo:
    def __init__(self, seed: list[dict] | None = None) -> None:
        self._rows: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._ver = 0
        for p in seed if seed is not None else seed_products():
            self._rows[p["sku"]] = {**p, "active": p.get("active", True), "updated_at": _now(), "updated_by": None}

    def get(self, sku):
        r = self._rows.get(sku)
        return json.loads(json.dumps(r, default=str)) if r else None

    def list(self, include_inactive=False):
        rows = [r for r in self._rows.values() if include_inactive or r["active"]]
        return [json.loads(json.dumps(r, default=str)) for r in sorted(rows, key=lambda r: (r["category"], r["price"]))]

    def create(self, product, by=None):
        with self._lock:
            if product["sku"] in self._rows:
                raise ValueError(f"Đã có sản phẩm mã {product['sku']}")
            self._rows[product["sku"]] = {**product, "active": product.get("active", True), "updated_at": _now(), "updated_by": by}
            self._ver += 1
        return self.get(product["sku"])

    def update(self, sku, changes, by=None):
        with self._lock:
            r = self._rows.get(sku)
            if not r:
                return None
            r.update({k: v for k, v in changes.items() if k in FIELDS}, updated_at=_now(), updated_by=by)
            self._ver += 1
        return self.get(sku)

    def version(self):
        return f"m{self._ver}"


class PostgresProductRepo:
    DDL = """
    CREATE TABLE IF NOT EXISTS products (
        sku              TEXT PRIMARY KEY,
        name             TEXT NOT NULL,
        category         TEXT NOT NULL,
        brand            TEXT NOT NULL DEFAULT '',
        price            BIGINT NOT NULL CHECK (price >= 0),
        specs            JSONB NOT NULL DEFAULT '{}',
        warranty_months  INT NOT NULL DEFAULT 12,
        stock            JSONB NOT NULL DEFAULT '{}',
        description      TEXT NOT NULL DEFAULT '',
        active           BOOLEAN NOT NULL DEFAULT true,
        updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_by       TEXT
    );
    CREATE INDEX IF NOT EXISTS products_category_idx ON products (category, price)
    """
    COLS = "sku, name, category, brand, price, specs, warranty_months, stock, description, active, updated_at, updated_by"

    def __init__(self, pool, seed: list[dict] | None = None) -> None:
        self.pool = pool
        with pool.connection() as conn:
            run_ddl(conn, self.DDL)
            empty = conn.execute("SELECT NOT EXISTS (SELECT 1 FROM products) AS e").fetchone()["e"]
        if empty:  # lần đầu: chuyển danh mục từ data/products.json vào DB
            for p in seed if seed is not None else seed_products():
                try:
                    self.create(p, by="seed")
                except ValueError:  # tiến trình khác vừa nạp cùng lúc
                    pass

    @staticmethod
    def _row(r: dict | None) -> dict | None:
        if not r:
            return None
        r = dict(r)
        r["updated_at"] = r["updated_at"].isoformat() if r.get("updated_at") else None
        return r

    @staticmethod
    def _val(k: str, v: Any) -> Any:
        if k in ("specs", "stock"):
            from psycopg.types.json import Jsonb
            return Jsonb(v or {})
        return v

    def get(self, sku):
        with self.pool.connection() as conn:
            return self._row(conn.execute(f"SELECT {self.COLS} FROM products WHERE sku = %s", (sku,)).fetchone())

    def list(self, include_inactive=False):
        where = "" if include_inactive else "WHERE active"
        with self.pool.connection() as conn:
            return [self._row(r) for r in conn.execute(f"SELECT {self.COLS} FROM products {where} ORDER BY category, price").fetchall()]

    def create(self, product, by=None):
        from psycopg.errors import UniqueViolation
        data = {"sku": product["sku"], **{k: product[k] for k in FIELDS if k in product}, "updated_by": by}
        cols = ", ".join(data)
        try:
            with self.pool.connection() as conn:
                row = conn.execute(f"INSERT INTO products ({cols}) VALUES ({', '.join(['%s'] * len(data))}) RETURNING {self.COLS}",
                                   [self._val(k, v) for k, v in data.items()]).fetchone()
        except UniqueViolation:
            raise ValueError(f"Đã có sản phẩm mã {product['sku']}") from None
        return self._row(row)

    def update(self, sku, changes, by=None):
        allowed = {k: v for k, v in changes.items() if k in FIELDS}
        if not allowed:
            return self.get(sku)
        sets = ", ".join(f"{k} = %s" for k in allowed)
        with self.pool.connection() as conn:
            row = conn.execute(f"UPDATE products SET {sets}, updated_at = now(), updated_by = %s WHERE sku = %s RETURNING {self.COLS}",
                               [*(self._val(k, v) for k, v in allowed.items()), by, sku]).fetchone()
        return self._row(row)

    def version(self):
        """Đổi khi có sản phẩm được thêm/sửa (dùng để làm mới cache danh mục và semantic cache)."""
        with self.pool.connection() as conn:
            r = conn.execute("SELECT count(*) AS n, max(updated_at) AS t FROM products").fetchone()
        return f"{r['n']}:{r['t'].timestamp() if r['t'] else 0}"
