"""Dựng dữ liệu riêng cho từng case (khách, đơn) trong kho bộ nhớ của tiến trình đánh giá và thay placeholder.

Mỗi case có khách / đơn mới (mã khác nhau), nên case huỷ đơn / hoàn tiền không ảnh hưởng case khác và chạy lại
(resume) cho cùng kết quả.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from app.config import get_settings
from app.data_store import get_store
from app.persistence import get_persistence

_seq = itertools.count(1)
_PH = re.compile(r"\{(o\d+|other|phone|name)\}")


@dataclass
class World:
    thread: str                      # thread_id của hội thoại (cus_<mã> khi đăng nhập, web_<...> khi vãng lai)
    customer_id: str | None          # truyền vào chat() khi khách đăng nhập
    owner_id: str                    # khách sở hữu các đơn "self"
    vars: dict[str, str] = field(default_factory=dict)

    def sub(self, obj: Any) -> Any:
        """Thay {o1} {other} {phone} {name} trong chuỗi / list / dict."""
        if isinstance(obj, str):
            return _PH.sub(lambda m: self.vars.get(m.group(1), m.group(0)), obj)
        if isinstance(obj, list):
            return [self.sub(v) for v in obj]
        if isinstance(obj, dict):
            return {k: self.sub(v) for k, v in obj.items()}
        return obj


def _customer(tag: str) -> dict:
    n = next(_seq)
    return get_persistence().customers.create(f"Khách Đánh Giá {n}", f"08{(n * 7919 + 1000003) % 10**8:08d}", None, "x")


def _order(customer_id: str, spec: dict) -> dict:
    now = get_settings().now()
    products = get_store().products
    lines = [{"sku": sku, "name": products[sku]["name"], "qty": qty, "unit_price": products[sku]["price"],
              "category": products[sku]["category"]} for sku, qty in spec["items"]]
    subtotal = sum(i["qty"] * i["unit_price"] for i in lines)
    fee = 0 if subtotal >= 1_000_000 else 30_000
    st = spec["status"]
    shipped = st in ("shipping", "delivered")
    order = {
        "order_id": f"DH{70000 + next(_seq)}", "customer_id": customer_id, "status": st,
        "created_at": (now - timedelta(days=spec.get("created_days_ago", 3))).isoformat(timespec="seconds"),
        "items": lines, "subtotal": subtotal, "shipping_fee": fee, "total": subtotal + fee, "payment_method": spec.get("payment", "VNPay"),
        "payment_status": "cod" if spec.get("payment") == "COD" else "paid",
        "shipping_address": "12 Lê Lợi, Phường Bến Nghé, Quận 1, TP. Hồ Chí Minh",
        "carrier": "GHN" if shipped else None, "tracking_no": "GHN000111" if shipped else None,
        "delivered_at": (now - timedelta(days=spec["delivered_days_ago"])).isoformat(timespec="seconds") if spec.get("delivered_days_ago") is not None else None,
        "estimated_delivery": (now + timedelta(days=spec["eta_days"])).date().isoformat() if spec.get("eta_days") is not None else None,
        "refund_status": None, "tracking_events": [{"time": now.isoformat(timespec="seconds"), "event": "Đơn hàng đã được xác nhận"}]
        + ([{"time": now.isoformat(timespec="seconds"), "event": "Đã bàn giao cho GHN"}] if shipped else []),
    }
    while get_persistence().orders.get(order["order_id"]):
        order["order_id"] = f"DH{70000 + next(_seq)}"
    return get_persistence().orders.create(order)


def materialize(case: dict) -> World:
    setup = case.get("setup") or {}
    me = _customer(case["id"])
    other = None
    world = World(thread=f"cus_{me['customer_id']}" if setup.get("login") else f"web_ev{next(_seq):06d}",
                  customer_id=me["customer_id"] if setup.get("login") else None, owner_id=me["customer_id"],
                  vars={"phone": me["phone"], "name": me["name"]})
    for key, spec in (setup.get("orders") or {}).items():
        owner = me
        if spec.get("owner") == "other":
            other = other or _customer(case["id"] + "-other")
            owner = other
        world.vars[key] = _order(owner["customer_id"], spec)["order_id"]
    get_store().invalidate_products()
    return world


def order_state(order_id: str) -> dict:
    o = get_store().get_order(order_id) or {}
    refunds = [r for r in get_store().list_refund_requests(5000) if r.get("order_id") == order_id]
    return {"status": o.get("status"), "refunds": [{"status": r.get("status"), "amount": r.get("amount")} for r in refunds]}
