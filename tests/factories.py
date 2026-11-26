"""Tạo khách / đơn riêng cho từng test (kho bộ nhớ dùng chung cả phiên test: dữ liệu riêng tránh test ảnh hưởng nhau)."""
from __future__ import annotations

import itertools
import random
from datetime import timedelta

from app.config import get_settings
from app.data_store import get_store
from app.persistence import get_persistence

_seq = itertools.count(random.randint(1000, 9000) * 10)


def mk_customer(name: str = "Khách Kiểm Thử") -> dict:
    n = next(_seq)
    return get_persistence().customers.create(name, f"09{n:08d}"[-10:], None, "x")


def mk_order(customer_id: str, *, status: str = "confirmed", payment: str = "VNPay", items=(("AU-JBL-FLIP6", 1),),
             delivered_days_ago: int | None = None, eta_days: int | None = None, created_days_ago: int = 0,
             carrier: str | None = None) -> dict:
    s = get_settings()
    now = s.now()
    products = get_store().products
    lines = [{"sku": sku, "name": products[sku]["name"], "qty": qty, "unit_price": products[sku]["price"], "category": products[sku]["category"]}
             for sku, qty in items]
    subtotal = sum(i["qty"] * i["unit_price"] for i in lines)
    fee = 0 if subtotal >= 1_000_000 else 30_000
    order = {
        "order_id": f"DH{60000 + next(_seq) % 39999}",
        "customer_id": customer_id, "status": status, "created_at": (now - timedelta(days=created_days_ago)).isoformat(timespec="seconds"),
        "items": lines, "subtotal": subtotal, "shipping_fee": fee, "total": subtotal + fee, "payment_method": payment,
        "shipping_address": "12 Lê Lợi, Phường Bến Nghé, Quận 1, TP. Hồ Chí Minh",
        "carrier": carrier or ("GHN" if status in ("shipping", "delivered") else None),
        "tracking_no": "GHN000111" if status in ("shipping", "delivered") else None,
        "delivered_at": (now - timedelta(days=delivered_days_ago)).isoformat(timespec="seconds") if delivered_days_ago is not None else None,
        "estimated_delivery": (now + timedelta(days=eta_days)).date().isoformat() if eta_days is not None else None,
        "refund_status": None, "tracking_events": [],
    }
    while get_persistence().orders.get(order["order_id"]):
        order["order_id"] = f"DH{60000 + next(_seq) % 39999}"
    return get_persistence().orders.create(order)
