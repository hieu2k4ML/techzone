"""Ảnh chụp dữ liệu cho các phân tích khách hàng.

Các phân tích cần cùng một tập dữ liệu (khách, đơn, phiếu, hoàn tiền, thao tác, ca, cảnh báo, lượt chat, đánh giá, hội thoại),
nên đọc một lần rồi giữ đệm `TTL` giây. Mốc thời gian được chuẩn hoá về giờ địa phương không múi giờ (`at()`), giống
root_cause, để so sánh được giữa bản ghi nghiệp vụ (chuỗi ISO giờ địa phương) và lượt chat (timestamptz).
Quy mô hiện tại đọc tối đa vài nghìn bản ghi mỗi loại; khi lớn hơn thì chuyển phần gom sang SQL / bảng tổng hợp.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.config import get_settings
from app.data_store import get_store
from app.persistence import get_persistence
from app.workflows.root_cause import _local, effective_now

TTL = 30.0
LIMIT = 5000
COMPLAINT_INTENTS = {"complaint", "refund", "tech_support"}


def at(v) -> datetime | None:
    """Mốc thời gian (chuỗi ISO / datetime có hoặc không múi giờ) -> giờ địa phương không múi giờ."""
    return _local(v)


@dataclass
class Snapshot:
    now: datetime
    customers: dict[str, dict]
    orders: list[dict]
    tickets: list[dict]
    refunds: list[dict]
    actions: list[dict]
    cases: list[dict]
    alerts: list[dict]
    turns: list[dict]
    feedback: dict[str, dict]           # turn_id -> đánh giá
    conversations: dict[str, dict]      # user_id -> dòng bảng conversations
    products: dict[str, dict]
    built_at: float = field(default_factory=time.monotonic)
    cache: dict = field(default_factory=dict)   # kết quả tính toán dùng lại trong cùng ảnh chụp (ví dụ mô hình hài lòng)

    # ---- tra cứu thường dùng ----
    def orders_by_customer(self) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        for o in self.orders:
            out.setdefault(o.get("customer_id"), []).append(o)
        return out

    def customer_of_user(self, user_id: str | None) -> str | None:
        """Khách của một hội thoại: từ bảng conversations, hoặc từ mã hội thoại cus_<mã khách>."""
        if not user_id:
            return None
        cid = (self.conversations.get(user_id) or {}).get("customer_id")
        if cid:
            return cid
        if user_id.startswith("cus_"):
            return user_id[4:]
        return None

    def turn_customer(self, t: dict) -> str | None:
        return t.get("customer_id") or self.customer_of_user(t.get("user_id"))


_lock = threading.Lock()
_cache: Snapshot | None = None


def load(fresh: bool = False) -> Snapshot:
    global _cache
    with _lock:
        if not fresh and _cache and time.monotonic() - _cache.built_at < TTL:
            return _cache
        _cache = _build()
        return _cache


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def _build() -> Snapshot:
    p, store = get_persistence(), get_store()
    now = effective_now()
    tz = timezone(timedelta(hours=get_settings().report_tz_offset_hours))
    since = (now - timedelta(days=400)).replace(tzinfo=tz)
    turns = sorted(p.analytics.turns_since(since), key=lambda t: t["created_at"])
    feedback = {f["turn_id"]: f for f in p.analytics.feedback_since(since)}
    return Snapshot(
        now=now,
        customers={c["customer_id"]: c for c in p.customers.list(LIMIT)},
        orders=p.orders.list(LIMIT),
        tickets=p.tickets.list(LIMIT),
        refunds=p.refunds.list(LIMIT),
        actions=p.actions.list(LIMIT),
        cases=p.cases.list(LIMIT),
        alerts=p.alerts.list(LIMIT),
        turns=turns,
        feedback=feedback,
        conversations={c["user_id"]: c for c in p.conversations.list(LIMIT)},
        products=store.products,
    )
