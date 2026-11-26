"""Proactive Customer Support: chủ động phát hiện vấn đề trước khi khách phải hỏi, và đề xuất cách xử lý.

Luật phát hiện (chạy định kỳ do Supervisor vận hành quyết định, hoặc nhân viên bấm "Quét ngay"):
  late_delivery        Đơn đang giao đã quá ngày giao dự kiến.                    -> đề xuất thông báo xin lỗi + cập nhật cho khách
  stuck_order          Đơn đã xác nhận / chờ xác nhận quá N ngày chưa bàn giao vận chuyển. -> đề xuất thông báo + nhắc kho
  known_issue          Khách mua sản phẩm đang có lỗi đã biết của hãng (trong 60 ngày). -> đề xuất gửi hướng dẫn khắc phục
  refund_sla           Yêu cầu hoàn tiền chờ duyệt quá N giờ.                        -> cảnh báo nội bộ (nhân viên duyệt)
  approval_sla         Thao tác chờ phê duyệt quá N giờ.                              -> cảnh báo nội bộ
  waiting_staff        Khách bấm chuyển nhân viên nhưng chưa ai nhận quá N phút.      -> cảnh báo nội bộ
  repeat_complaints    Khách có từ 2 phiếu / đánh giá 👎 trở lên trong 7 ngày.         -> cảnh báo nội bộ (ưu tiên chăm sóc)

Mỗi cảnh báo có khoá chống trùng (luật + đối tượng): quét lại không tạo trùng; điều kiện hết (đơn đã giao...) thì cảnh báo tự
đóng và thông báo chưa gửi bị huỷ. Thông báo tới khách KHÔNG tự gửi: tạo yêu cầu `notification.send` qua Action Gateway
(hệ thống chỉ được đề xuất, nhân viên duyệt nội dung). Khi khách tự nhắn tới, Supervisor nhắc khéo các vấn đề đang mở của
khách trong câu trả lời (proactive notes).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from app import actions
from app.actions import Actor
from app.config import get_settings
from app.data_store import get_store
from app.persistence import get_persistence

log = logging.getLogger(__name__)

RULES = {
    "late_delivery": "Đơn giao trễ so với dự kiến",
    "stuck_order": "Đơn chậm bàn giao vận chuyển",
    "known_issue": "Khách mua sản phẩm có lỗi đã biết",
    "refund_sla": "Hoàn tiền chờ duyệt quá hạn",
    "approval_sla": "Thao tác chờ phê duyệt quá hạn",
    "waiting_staff": "Khách chờ nhân viên quá lâu",
    "repeat_complaints": "Khách khiếu nại nhiều lần",
}
CUSTOMER_FACING = {"late_delivery", "stuck_order", "known_issue"}
OPEN = ("open", "notified")


def _repo():
    return get_persistence().alerts


def _now() -> datetime:
    return get_settings().now()


def _ts() -> str:
    return _now().isoformat(timespec="seconds")


def _parse(iso) -> datetime | None:
    if isinstance(iso, datetime):
        return iso.replace(tzinfo=None) if iso.tzinfo is None else iso.astimezone(timezone(timedelta(hours=get_settings().report_tz_offset_hours))).replace(tzinfo=None)
    try:
        return datetime.fromisoformat(str(iso)).replace(tzinfo=None) if iso else None
    except ValueError:
        return None


def _first_name(customer_id: str | None) -> str:
    name = get_store().customer_name(customer_id) or ""
    return name.split()[-1] if name else "anh/chị"


# ------------------------------------------------------------------ phát hiện
def detect(now: datetime | None = None) -> list[dict]:
    """Chạy toàn bộ luật, trả về danh sách phát hiện (chưa lưu)."""
    s = get_settings()
    now = now or _now()
    store, p = get_store(), get_persistence()
    found: list[dict] = []
    orders = p.orders.list(5000)

    for o in orders:
        if o["status"] == "shipping" and o.get("estimated_delivery"):
            eta = _parse(o["estimated_delivery"])
            if eta and now.date() > eta.date():
                late = (now.date() - eta.date()).days
                found.append({
                    "rule": "late_delivery", "key": f"late_delivery:{o['order_id']}", "severity": "high" if late >= 3 else "medium",
                    "customer_id": o["customer_id"], "order_id": o["order_id"],
                    "title": f"Đơn {o['order_id']} trễ {late} ngày so với dự kiến ({eta.date().isoformat()})",
                    "detail": {"carrier": o.get("carrier"), "tracking_no": o.get("tracking_no"), "days_late": late},
                    "message": (f"Dạ TechZone xin lỗi {_first_name(o['customer_id'])}, đơn {o['order_id']} đang giao chậm hơn dự kiến "
                                f"({eta.strftime('%d/%m')}). Bên em đã liên hệ {o.get('carrier') or 'đơn vị vận chuyển'} để ưu tiên giao sớm "
                                "và sẽ cập nhật ngay khi có thông tin mới. Anh/chị cần hỗ trợ thêm cứ nhắn em ạ."),
                    "note": f"Gợi ý: hỏi {o.get('carrier') or 'đơn vị vận chuyển'} mã {o.get('tracking_no') or '(chưa có)'}"})
        if o["status"] in ("pending", "confirmed"):
            created = _parse(o.get("created_at"))
            if created and (now - created).days >= s.stuck_order_days:
                days = (now - created).days
                found.append({
                    "rule": "stuck_order", "key": f"stuck_order:{o['order_id']}", "severity": "high" if days >= 2 * s.stuck_order_days else "medium",
                    "customer_id": o["customer_id"], "order_id": o["order_id"],
                    "title": f"Đơn {o['order_id']} {days} ngày chưa bàn giao vận chuyển",
                    "detail": {"status": o["status"], "days": days},
                    "message": (f"Dạ TechZone xin lỗi {_first_name(o['customer_id'])}, đơn {o['order_id']} đang được chuẩn bị lâu hơn dự kiến. "
                                "Bên em đang ưu tiên xử lý và sẽ báo ngay khi đơn được bàn giao vận chuyển. Nếu không muốn chờ, "
                                "anh/chị có thể nhắn em để huỷ đơn miễn phí ạ."),
                    "note": "Gợi ý: kiểm tra tồn kho / nhắc kho xuất hàng"})
        if o["status"] == "delivered" and o.get("delivered_at"):
            delivered = _parse(o["delivered_at"])
            if delivered and (now - delivered).days <= 60:
                skus = {it["sku"] for it in o["items"]}
                for issue in store.known_issues:
                    since = _parse(issue.get("since"))
                    if issue["sku"] in skus and (not since or delivered >= since - timedelta(days=60)):
                        name = next(it["name"] for it in o["items"] if it["sku"] == issue["sku"])
                        found.append({
                            "rule": "known_issue", "key": f"known_issue:{o['order_id']}:{issue['sku']}", "severity": "low",
                            "customer_id": o["customer_id"], "order_id": o["order_id"],
                            "title": f"{o['order_id']}: {name} thuộc diện lỗi đã biết",
                            "detail": {"sku": issue["sku"], "issue": issue["issue"]},
                            "message": (f"Dạ TechZone gửi {_first_name(o['customer_id'])} lưu ý về {name} (đơn {o['order_id']}): {issue['issue']} "
                                        "Nếu sản phẩm vẫn gặp lỗi, anh/chị nhắn em để được bảo hành hoặc đổi mới theo chính sách ạ."),
                            "note": "Gợi ý: gửi hướng dẫn khắc phục trước khi khách phải hỏi"})

    for r in store.list_refund_requests(2000):
        created = _parse(r.get("created_at"))
        if r.get("status") == "pending_human_review" and created and (now - created) >= timedelta(hours=s.refund_sla_hours):
            hours = int((now - created).total_seconds() // 3600)
            found.append({"rule": "refund_sla", "key": f"refund_sla:{r['request_id']}", "severity": "high",
                          "customer_id": r.get("customer_id"), "order_id": r.get("order_id"),
                          "title": f"Hoàn tiền {r['request_id']} chờ duyệt {hours} giờ (SLA {s.refund_sla_hours} giờ)",
                          "detail": {"request_id": r["request_id"], "amount": r.get("amount"), "hours": hours}})

    for a in actions.list_actions(status="pending_approval", limit=2000):
        created = _parse(a.get("created_at"))
        if a.get("action") != "refund.create" and created and (now - created) >= timedelta(hours=s.refund_sla_hours):
            found.append({"rule": "approval_sla", "key": f"approval_sla:{a['action_id']}", "severity": "medium",
                          "customer_id": a.get("customer_id"), "order_id": a.get("order_id"),
                          "title": f"{a['title']} {a['action_id']} chờ duyệt quá {s.refund_sla_hours} giờ",
                          "detail": {"action_id": a["action_id"]}})

    real_now = datetime.now(timezone.utc)
    for c in p.conversations.list(limit=2000):
        upd = c.get("updated_at")
        if c.get("mode") == "staff" and not c.get("assigned_to") and isinstance(upd, datetime):
            mins = int((real_now - (upd if upd.tzinfo else upd.replace(tzinfo=timezone.utc))).total_seconds() // 60)
            if mins >= s.waiting_staff_sla_minutes:
                found.append({"rule": "waiting_staff", "key": f"waiting_staff:{c['user_id']}", "severity": "high",
                              "customer_id": c.get("customer_id"), "user_id": c["user_id"],
                              "title": f"Khách {store.customer_name(c.get('customer_id')) or c['user_id']} chờ nhân viên {mins} phút",
                              "detail": {"user_id": c["user_id"], "minutes": mins}})

    week_ago = now - timedelta(days=7)
    per_customer: dict[str, list[str]] = {}
    for t in store.list_tickets(3000):
        created = _parse(t.get("created_at"))
        if t.get("customer_id") and created and created >= week_ago:
            per_customer.setdefault(t["customer_id"], []).append(t["ticket_id"])
    for cid, ids in per_customer.items():
        if len(ids) >= 2:
            found.append({"rule": "repeat_complaints", "key": f"repeat_complaints:{cid}", "severity": "medium", "customer_id": cid,
                          "title": f"{store.customer_name(cid) or cid}: {len(ids)} phiếu trong 7 ngày",
                          "detail": {"tickets": ids[:10]}})
    return found


# ------------------------------------------------------------------ lưu cảnh báo + đề xuất thao tác
def _open_by_key() -> dict[str, dict]:
    return {a["key"]: a for a in _repo().list(5000) if a.get("status") in OPEN}


def scan(now: datetime | None = None) -> dict:
    """Phát hiện -> tạo cảnh báo mới (kèm đề xuất thông báo chờ duyệt), cập nhật cảnh báo cũ, tự đóng cảnh báo đã hết."""
    now = now or _now()
    found = detect(now)
    existing = _open_by_key()
    created, updated, proposed = [], [], []
    for f in found:
        old = existing.pop(f["key"], None)
        if old:
            _repo().update(old["alert_id"], {"last_seen_at": _ts(), "title": f["title"], "severity": f["severity"], "detail": f["detail"]})
            updated.append(old["alert_id"])
            continue
        alert = _repo().add({**{k: v for k, v in f.items() if k != "message"}, "status": "open", "created_at": _ts(), "last_seen_at": _ts(),
                             "customer_facing": f["rule"] in CUSTOMER_FACING, "suggested_message": f.get("message")})
        created.append(alert["alert_id"])
        if f["rule"] in CUSTOMER_FACING and f.get("customer_id") and f.get("message"):
            rec = actions.request("notification.send", {"customer_id": f["customer_id"], "message": f["message"], "reason": f["rule"],
                                                        "order_id": f.get("order_id"), "alert_id": alert["alert_id"], "severity": f["severity"]},
                                  Actor.system("proactive"), idempotency_key=f"proactive:{f['key']}",
                                  links={"alert_id": alert["alert_id"]})
            _repo().update(alert["alert_id"], {"action_id": rec["action_id"], "action_status": rec["status"],
                                               **({"status": "notified", "notified_at": _ts()} if rec["status"] == "executed" else {})})
            proposed.append(rec["action_id"])
    resolved = []
    for gone in existing.values():  # điều kiện không còn (đơn đã giao, đã duyệt...): đóng + huỷ thông báo chưa gửi
        _repo().update(gone["alert_id"], {"status": "resolved", "resolved_at": _ts(), "resolution": "Điều kiện cảnh báo không còn"})
        if gone.get("action_id"):
            actions.cancel(gone["action_id"], "Cảnh báo đã tự hết (điều kiện không còn)", by="system:proactive")
        resolved.append(gone["alert_id"])
    return {"found": len(found), "created": created, "updated": updated, "resolved": resolved, "proposed_notifications": proposed,
            "by_rule": {r: sum(f["rule"] == r for f in found) for r in RULES}}


def list_alerts(status: str | None = None, customer_id: str | None = None, limit: int = 300) -> list[dict]:
    rows = _repo().list(5000)
    if status:
        wanted = set(status.split(","))
        rows = [a for a in rows if a.get("status") in wanted]
    if customer_id:
        rows = [a for a in rows if a.get("customer_id") == customer_id]
    sev = {"high": 0, "medium": 1, "low": 2}
    return sorted(rows, key=lambda a: (a.get("status") not in OPEN, sev.get(a.get("severity"), 3), a.get("created_at", "")))[:limit]


def set_status(alert_id: str, status: str, by: str, note: str | None = None) -> dict | None:
    alert = _repo().get(alert_id)
    if not alert:
        return None
    if status in ("dismissed", "resolved") and alert.get("action_id"):
        actions.cancel(alert["action_id"], f"Cảnh báo được đánh dấu {status} bởi {by}", by=f"staff:{by}")
    return _repo().update(alert_id, {"status": status, "resolved_at": _ts(), "resolution": note or status, "resolved_by": by})


def notes_for_customer(customer_id: str | None) -> list[dict]:
    """Vấn đề đang mở liên quan khách (để Supervisor nhắc khi khách nhắn tới): chỉ loại hướng tới khách, chưa nhắc trong chat."""
    if not customer_id:
        return []
    out = []
    for a in list_alerts(status="open,notified", customer_id=customer_id):
        if not a.get("customer_facing") or a.get("mentioned_in_chat"):
            continue
        d, oid = a.get("detail") or {}, a.get("order_id")
        text = {
            "late_delivery": f"Ngoài ra, đơn {oid} của anh/chị đang giao chậm hơn dự kiến; bên em đã liên hệ đơn vị vận chuyển để ưu tiên giao sớm ạ.",
            "stuck_order": f"Ngoài ra, đơn {oid} đang được chuẩn bị lâu hơn dự kiến, bên em đang ưu tiên xử lý; nếu không muốn chờ, anh/chị có thể yêu cầu huỷ miễn phí ạ.",
            "known_issue": f"Ngoài ra, sản phẩm trong đơn {oid} có lưu ý từ hãng: {d.get('issue', '')}",
        }.get(a["rule"], a["title"])
        out.append({"alert_id": a["alert_id"], "rule": a["rule"], "title": a["title"], "customer_text": text})
    return out[:2]


def mark_mentioned(alert_ids: list[str], turn_id: str | None) -> None:
    for aid in alert_ids:
        _repo().update(aid, {"mentioned_in_chat": turn_id or True, "mentioned_at": _ts()})


def open_count() -> int:
    counts = _repo().count_by_status()
    return counts.get("open", 0) + counts.get("notified", 0)
