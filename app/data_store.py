"""Tầng dữ liệu cho agent và API.

- Danh mục sản phẩm: app/products.py (PostgreSQL hoặc bộ nhớ; lần đầu nạp từ data/products.json), cache vài giây.
- KB (data/kb.json): đọc vào bộ nhớ khi khởi động.
- Khách hàng + đơn hàng: tài khoản/đơn thật trong PostgreSQL (app/customers.py), không còn dữ liệu giả lập.
- Phiếu hỗ trợ + yêu cầu hoàn tiền: app/records.py.
"""
from __future__ import annotations

import json
import threading
import time
from functools import lru_cache
from typing import Any

from app.config import get_settings


class DataStore:
    def __init__(self) -> None:
        s = get_settings()
        load = lambda name: json.loads((s.data_dir / f"{name}.json").read_text(encoding="utf-8"))
        self._catalog: dict[str, dict] | None = None
        self._catalog_ver = ""   # nội dung danh mục (tên, giá...): semantic cache phụ thuộc vào giá trị này
        self._stock_ver = ""     # tồn kho (đổi mỗi lần khách đặt / huỷ đơn): chỉ làm mới cache danh mục
        self._catalog_at = 0.0
        self._catalog_lock = threading.Lock()
        kb = load("kb")
        self.kb_articles: list[dict] = kb["articles"]
        self.known_issues: list[dict] = kb["known_issues"]

    @staticmethod
    def _p():
        from app.persistence import get_persistence  # import muộn để tránh vòng import
        return get_persistence()

    # ---- sản phẩm ----
    CATALOG_CHECK_SECONDS = 15  # nhiều tiến trình: kiểm tra phiên bản danh mục định kỳ để thấy thay đổi từ dashboard

    @property
    def products(self) -> dict[str, dict]:
        """Toàn bộ danh mục theo SKU, gồm cả sản phẩm ngừng bán (active=false) để tra cứu đơn cũ;
        tool của bot và trang công khai tự lọc sản phẩm đang bán."""
        with self._catalog_lock:
            now = time.monotonic()
            if self._catalog is None or now - self._catalog_at > self.CATALOG_CHECK_SECONDS:
                repo = self._p().products
                ver, stock_ver = repo.version(), repo.stock_version()
                if self._catalog is None or ver != self._catalog_ver or stock_ver != self._stock_ver:
                    self._catalog = {p["sku"]: p for p in repo.list(include_inactive=True)}
                    self._catalog_ver, self._stock_ver = ver, stock_ver
                self._catalog_at = now
            return self._catalog

    @property
    def catalog_version(self) -> str:
        self.products  # noqa: B018 - làm mới nếu cần
        return self._catalog_ver

    def invalidate_products(self) -> None:
        with self._catalog_lock:
            self._catalog = None

    def active_products(self) -> list[dict]:
        return [p for p in self.products.values() if p.get("active", True)]

    # ---- khách hàng ----
    def get_customer(self, customer_id: str | None) -> dict | None:
        return self._p().customers.get(customer_id) if customer_id else None

    def customer_by_phone(self, phone: str) -> dict | None:
        phone = normalize_phone(phone)
        return self._p().customers.by_phone(phone) if phone else None

    def customer_name(self, customer_id: str | None) -> str | None:
        c = self.get_customer(customer_id)
        return c["name"] if c else None

    # ---- đơn hàng ----
    def get_order(self, order_id: str) -> dict | None:
        return self._p().orders.get(order_id.strip().upper())

    def orders_of(self, customer_id: str, limit: int = 50) -> list[dict]:
        return self._p().orders.by_customer(customer_id, limit)

    # ---- phiếu hỗ trợ / yêu cầu hoàn tiền (PostgreSQL hoặc bộ nhớ + JSONL, xem app/persistence.py) ----
    @staticmethod
    def _tickets():
        from app.persistence import get_persistence  # import muộn để tránh vòng import
        return get_persistence().tickets

    @staticmethod
    def _refunds():
        from app.persistence import get_persistence
        return get_persistence().refunds

    def add_ticket(self, ticket: dict) -> dict:
        return self._tickets().add(ticket)

    def list_tickets(self, limit: int = 500) -> list[dict]:
        return self._tickets().list(limit)

    def update_ticket(self, ticket_id: str, **changes: Any) -> dict | None:
        return self._tickets().update(ticket_id, changes)

    def add_refund_request(self, req: dict) -> dict:
        return self._refunds().add(req)

    def list_refund_requests(self, limit: int = 500) -> list[dict]:
        return self._refunds().list(limit)

    def get_refund_request(self, request_id: str) -> dict | None:
        return self._refunds().get(request_id)

    def update_refund_request(self, request_id: str, *, expect_status: str | None = None, **changes: Any) -> dict | None:
        """expect_status: chỉ cập nhật khi trạng thái hiện tại khớp (tránh 2 nhân viên duyệt cùng lúc)."""
        return self._refunds().update(request_id, changes, expect_status=expect_status)

    def ticket_counts(self) -> dict[str, int]:
        return self._tickets().count_by_status()

    def refund_counts(self) -> dict[str, int]:
        return self._refunds().count_by_status()


def normalize_phone(phone: str) -> str:
    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    if digits.startswith("84") and len(digits) == 11:
        digits = "0" + digits[2:]
    return digits


@lru_cache
def get_store() -> DataStore:
    return DataStore()
