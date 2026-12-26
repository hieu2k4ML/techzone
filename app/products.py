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

FIELDS = ("name", "category", "brand", "price", "specs", "warranty_months", "stock", "description", "active", "images", "image_credits")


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
    def adjust_stock(self, moves: list[tuple[str, str, int]]) -> None: ...
    def version(self) -> str: ...
    def stock_version(self) -> str: ...


class OutOfStock(ValueError):
    """Không đủ hàng để trừ tồn kho (không trừ gì cả)."""


def _apply_moves(stocks: dict[str, dict], names: dict[str, str], moves: list[tuple[str, str, int]]) -> dict[str, dict]:
    """Tính tồn kho mới cho các SKU; raise OutOfStock nếu có kho bị âm. stocks: sku -> {thành phố: số}."""
    new = {sku: dict(st or {}) for sku, st in stocks.items()}
    for sku, city, delta in moves:
        if sku not in new:
            raise OutOfStock(f"Không có sản phẩm mã {sku}")
        v = int(new[sku].get(city, 0)) + delta
        if v < 0:
            raise OutOfStock(f"{names.get(sku, sku)} không đủ hàng tại kho {city}")
        new[sku][city] = v
    return new


class MemoryProductRepo:
    def __init__(self, seed: list[dict] | None = None) -> None:
        self._rows: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._ver = 0
        self._stock_ver = 0
        for p in seed if seed is not None else seed_products():
            self._rows[p["sku"]] = {"images": [], "image_credits": {}, **p, "active": p.get("active", True), "updated_at": _now(), "updated_by": None}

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
            self._rows[product["sku"]] = {"images": [], "image_credits": {}, **product, "active": product.get("active", True), "updated_at": _now(), "updated_by": by}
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

    def adjust_stock(self, moves):
        """Trừ / cộng tồn kho (sku, thành phố, delta) theo kiểu tất cả hoặc không gì cả (khách đặt hàng, huỷ đơn)."""
        with self._lock:
            skus = {m[0] for m in moves}
            new = _apply_moves({s: self._rows[s]["stock"] for s in skus if s in self._rows},
                               {s: self._rows[s]["name"] for s in skus if s in self._rows}, moves)
            for sku, st in new.items():
                self._rows[sku]["stock"] = st
            self._stock_ver += 1

    def version(self):
        return f"m{self._ver}"

    def stock_version(self):
        return f"s{self._stock_ver}"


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
    CREATE INDEX IF NOT EXISTS products_category_idx ON products (category, price);
    ALTER TABLE products ADD COLUMN IF NOT EXISTS stock_rev BIGINT NOT NULL DEFAULT 0;
    ALTER TABLE products ADD COLUMN IF NOT EXISTS images JSONB NOT NULL DEFAULT '[]';
    ALTER TABLE products ADD COLUMN IF NOT EXISTS image_credits JSONB NOT NULL DEFAULT '{}'
    """
    COLS = "sku, name, category, brand, price, specs, warranty_months, stock, description, active, images, image_credits, updated_at, updated_by"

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
        if k in ("specs", "stock", "images", "image_credits"):
            from psycopg.types.json import Jsonb
            return Jsonb(v if v is not None else ([] if k == "images" else {}))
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

    def adjust_stock(self, moves):
        """Trừ / cộng tồn kho trong một transaction, khoá các dòng sản phẩm liên quan (FOR UPDATE) để hai khách đặt cùng lúc
        không bán quá số hàng còn. Không đổi updated_at (để không làm mất semantic cache chính sách), chỉ tăng stock_rev."""
        from psycopg.types.json import Jsonb
        skus = sorted({m[0] for m in moves})
        with self.pool.connection() as conn, conn.transaction():
            rows = conn.execute("SELECT sku, name, stock FROM products WHERE sku = ANY(%s) ORDER BY sku FOR UPDATE", (skus,)).fetchall()
            new = _apply_moves({r["sku"]: r["stock"] for r in rows}, {r["sku"]: r["name"] for r in rows}, moves)
            for sku, st in new.items():
                conn.execute("UPDATE products SET stock = %s, stock_rev = stock_rev + 1 WHERE sku = %s", (Jsonb(st), sku))

    def stock_version(self):
        with self.pool.connection() as conn:
            return f"s{conn.execute('SELECT coalesce(sum(stock_rev), 0) AS n FROM products').fetchone()['n']}"

    def version(self):
        """Đổi khi có sản phẩm được thêm/sửa (dùng để làm mới cache danh mục và semantic cache)."""
        with self.pool.connection() as conn:
            r = conn.execute("SELECT count(*) AS n, max(updated_at) AS t FROM products").fetchone()
        return f"{r['n']}:{r['t'].timestamp() if r['t'] else 0}"
