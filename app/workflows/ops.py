"""Supervisor vận hành: quyết định KHI NÀO chạy workflow nào, dựa trên tín hiệu thật thay vì lịch cứng, và ghi lý do.

Mỗi chu kỳ (mặc định 5 phút, chạy nền khi OPS_AUTOPILOT=true) Supervisor đọc tín hiệu:
  - thời gian từ lần quét chủ động trước, số đơn quá hạn giao chưa có cảnh báo      -> Proactive Customer Support
  - số khiếu nại / sự cố 24 giờ qua và mức tăng so với 24 giờ trước đó, thời gian nghỉ -> Root Cause Analysis
  - số câu bot chưa trả lời được kể từ lần tìm trước, thời gian từ lần trước           -> Knowledge Gap Discovery
rồi quyết định chạy / bỏ qua từng workflow kèm lý do. Nhân viên cũng có thể hỏi bằng câu tự nhiên ("vì sao tuần này nhiều
khiếu nại?") - Supervisor chọn workflow phù hợp và trả kết quả. Mọi lần chạy lưu ở bảng ops_runs (nhật ký Supervisor).
"""
from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, timedelta, timezone

from app.config import get_settings
from app.persistence import get_persistence
from app.tools.base import strip_accents
from app.workflows import counterfactual, knowledge_gaps, proactive, root_cause

log = logging.getLogger(__name__)
_lock = threading.Lock()  # một chu kỳ tại một thời điểm (nền + bấm tay)

OPS = ("proactive_support", "root_cause", "knowledge_gaps")


def _repo():
    return get_persistence().ops_runs


def _now() -> datetime:
    return root_cause.effective_now()


def _ts() -> str:
    return _now().isoformat(timespec="seconds")


def _last(cap: str) -> dict | None:
    return next((r for r in _repo().list(2000) if r.get("capability") == cap and r.get("status") == "done"), None)


def _age(run: dict | None, now: datetime) -> float | None:
    """Số giờ từ lần chạy trước (None = chưa từng chạy)."""
    if not run:
        return None
    try:
        return (now - datetime.fromisoformat(run["started_at"])).total_seconds() / 3600
    except (ValueError, KeyError):
        return None


def signals(now: datetime | None = None) -> dict:
    now = now or _now()
    p = get_persistence()
    open_keys = {a.get("key") for a in proactive.list_alerts(status="open,notified", limit=5000)}
    late = 0
    for o in p.orders.list(5000):
        eta = o.get("estimated_delivery")
        if o["status"] == "shipping" and eta and now.date() > datetime.fromisoformat(eta).date() and f"late_delivery:{o['order_id']}" not in open_keys:
            late += 1
    last_kg = _last("knowledge_gaps")
    kg_since = datetime.fromisoformat(last_kg["started_at"]) if last_kg else now - timedelta(hours=get_settings().kg_interval_hours)
    tz = timezone(timedelta(hours=get_settings().report_tz_offset_hours))
    return {
        "hours_since_proactive": _age(_last("proactive_support"), now),
        "late_shipments_unalerted": late,
        "complaints_24h": len(root_cause.collect(now - timedelta(hours=24), now + timedelta(minutes=1))),
        "complaints_prev_24h": len(root_cause.collect(now - timedelta(hours=48), now - timedelta(hours=24))),
        "hours_since_rca": _age(_last("root_cause"), now),
        "unanswered_since_kg": knowledge_gaps.unanswered_since(kg_since.replace(tzinfo=tz)),
        "hours_since_kg": _age(last_kg, now),
    }


def decide(now: datetime | None = None, sig: dict | None = None) -> list[dict]:
    """Quyết định chạy / bỏ qua từng workflow vận hành, kèm lý do có số liệu."""
    s = get_settings()
    sig = sig or signals(now)
    out = []

    h = sig["hours_since_proactive"]
    if h is None:
        out.append({"capability": "proactive_support", "run": True, "reason": "Chưa quét chủ động lần nào"})
    elif sig["late_shipments_unalerted"]:
        out.append({"capability": "proactive_support", "run": True,
                    "reason": f"Có {sig['late_shipments_unalerted']} đơn quá hạn giao chưa được cảnh báo"})
    elif h * 60 >= s.proactive_interval_minutes:
        out.append({"capability": "proactive_support", "run": True,
                    "reason": f"Đã {int(h * 60)} phút từ lần quét trước (chu kỳ {s.proactive_interval_minutes} phút)"})
    else:
        out.append({"capability": "proactive_support", "run": False, "reason": f"Vừa quét {int(h * 60)} phút trước, chưa có tín hiệu mới"})

    n, prev, hr = sig["complaints_24h"], sig["complaints_prev_24h"], sig["hours_since_rca"]
    cooled = hr is None or hr >= s.rca_cooldown_hours
    if n >= s.rca_min_events and cooled:
        out.append({"capability": "root_cause", "run": True, "reason": f"{n} khiếu nại / sự cố trong 24 giờ (ngưỡng {s.rca_min_events})"})
    elif prev and n >= 3 and n >= 1.5 * prev and cooled:
        out.append({"capability": "root_cause", "run": True, "reason": f"Khiếu nại tăng {round((n - prev) / prev * 100)}% so với 24 giờ trước ({prev} → {n})"})
    elif not cooled and n >= s.rca_min_events:
        out.append({"capability": "root_cause", "run": False, "reason": f"Đã phân tích {hr:.1f} giờ trước (nghỉ tối thiểu {s.rca_cooldown_hours} giờ)"})
    else:
        out.append({"capability": "root_cause", "run": False, "reason": f"{n} khiếu nại / sự cố trong 24 giờ, dưới ngưỡng {s.rca_min_events}"})

    u, hk = sig["unanswered_since_kg"], sig["hours_since_kg"]
    if u >= s.kg_min_unanswered:
        out.append({"capability": "knowledge_gaps", "run": True, "reason": f"{u} câu bot chưa trả lời được kể từ lần tìm trước (ngưỡng {s.kg_min_unanswered})"})
    elif u and (hk is None or hk >= s.kg_interval_hours):
        out.append({"capability": "knowledge_gaps", "run": True, "reason": f"Định kỳ {s.kg_interval_hours} giờ và có {u} câu mới chưa trả lời được"})
    else:
        out.append({"capability": "knowledge_gaps", "run": False, "reason": f"{u} câu chưa trả lời được kể từ lần trước, chưa cần tìm"})
    return out


def _summarize(cap: str, result: dict) -> str:
    if cap == "proactive_support":
        return (f"Phát hiện {result['found']} vấn đề: {len(result['created'])} cảnh báo mới, {len(result['proposed_notifications'])} thông báo "
                f"chờ duyệt, {len(result['resolved'])} cảnh báo tự đóng")
    if cap == "root_cause":
        return result.get("summary") or ""
    if cap == "knowledge_gaps":
        return f"{result['signals']} câu có dấu hiệu thiếu tri thức: {len(result['created'])} lỗ hổng mới, cập nhật {len(result['updated'])}"
    if cap == "counterfactual":
        best = next((o for o in result["options"] if o["key"] == result["recommended"]), None)
        return f"Đơn {result['order_id']}: đề xuất {best['title'] if best else 'không có phương án khả thi'} ({len(result['options'])} phương án đã so sánh)"
    return ""


def run_capability(cap: str, *, trigger: str, reason: str, by: str = "supervisor", **params) -> dict:
    run = _repo().add({"capability": cap, "trigger": trigger, "reason": reason, "by": by, "params": params, "status": "running",
                       "started_at": _ts(), "created_at": _ts()})
    try:
        if cap == "proactive_support":
            result = proactive.scan()
        elif cap == "root_cause":
            result = root_cause.analyze(days=params.get("days"))
        elif cap == "knowledge_gaps":
            result = knowledge_gaps.discover(days=params.get("days") or 30)
        elif cap == "counterfactual":
            from app.data_store import get_store
            order = get_store().get_order(params["order_id"])
            if not order:
                raise ValueError(f"Không tìm thấy đơn {params['order_id']}")
            result = counterfactual.simulate(order, situation=params.get("situation") or "defective", opened=params.get("opened"),
                                             preference=params.get("preference"))
        else:
            raise ValueError(f"Không có capability '{cap}'")
        return _repo().update(run["run_id"], {"status": "done", "finished_at": _ts(), "summary": _summarize(cap, result), "result": result}) or run
    except Exception as e:
        log.exception("Supervisor vận hành: chạy %s lỗi", cap)
        return _repo().update(run["run_id"], {"status": "failed", "finished_at": _ts(), "error": str(e) or type(e).__name__}) or run


def run_cycle(trigger: str = "schedule", by: str = "supervisor") -> dict:
    """Một chu kỳ: đọc tín hiệu, quyết định, chạy các workflow được chọn."""
    if not _lock.acquire(blocking=False):
        return {"skipped": "Một chu kỳ khác đang chạy", "decisions": [], "runs": []}
    try:
        sig = signals()
        decisions = decide(sig=sig)
        runs = [run_capability(d["capability"], trigger=trigger, reason=d["reason"], by=by) for d in decisions if d["run"]]
        return {"signals": sig, "decisions": decisions, "runs": [{k: r.get(k) for k in ("run_id", "capability", "status", "summary")} for r in runs]}
    finally:
        _lock.release()


# ------------------------------------------------------------------ nhân viên hỏi bằng câu tự nhiên
_ROUTES = [
    ("counterfactual", re.compile(r"\b(so sanh|phuong an|mo phong|nen xu ly|nen chon|counterfactual|what if)\b")),
    ("root_cause", re.compile(r"\b(nguyen nhan|vi sao|tai sao|root cause|goc re|khieu nai (tang|nhieu)|phan tich khieu nai|van de chung)\b")),
    ("knowledge_gaps", re.compile(r"\b(lo hong|thieu tai lieu|tri thuc|khong tra loi duoc|chua tra loi|bot khong biet|cau hoi kho|knowledge)\b")),
    ("proactive_support", re.compile(r"\b(chu dong|tre|cham|canh bao|quet|giao lau|sla|proactive|don treo)\b")),
]
_SITUATIONS = [("wrong_item", r"\b(giao sai|thieu)\b"), ("damaged_in_shipping", r"\b(hu hong|be vo|mop)\b"),
               ("change_of_mind", r"\b(doi y|khong thich)\b"), ("cancel_order", r"\bhuy\b"), ("defective", r"\b(loi|hong|khong len|sua)\b")]


def ask(goal: str, staff: dict) -> dict:
    """Supervisor chọn workflow cho yêu cầu của nhân viên (luật từ khoá, giải thích được) rồi chạy."""
    text = strip_accents(goal)
    order = re.search(r"\bdh\s?(\d{4,6})\b", text)
    cap = next((c for c, rx in _ROUTES if rx.search(text)), None)
    if order and cap in (None, "counterfactual"):
        cap = "counterfactual"
    if not cap:
        return {"capability": None, "reason": "Chưa xác định được cần chạy workflow nào. Hãy hỏi về nguyên nhân khiếu nại, lỗ hổng tri thức, "
                                              "vấn đề cần chủ động xử lý, hoặc so sánh phương án cho một mã đơn (DHxxxxx).", "run": None}
    params: dict = {}
    if cap == "counterfactual":
        if not order:
            return {"capability": cap, "reason": "So sánh phương án cần mã đơn (DHxxxxx)", "run": None}
        params["order_id"] = f"DH{order.group(1)}"
        params["situation"] = next((sit for sit, rx in _SITUATIONS if re.search(rx, text)), "defective")
        params["opened"] = bool(re.search(r"da mo|mo hop|boc seal", text))
    days = re.search(r"(\d{1,2})\s*ngay", text)
    if cap in ("root_cause", "knowledge_gaps"):
        params["days"] = int(days.group(1)) if days else (7 if "tuan" in text else None)
    reason = f"Nhân viên hỏi: “{goal[:120]}” → chọn {cap}"
    run = run_capability(cap, trigger="manual", reason=reason, by=staff.get("username", "staff"), **params)
    return {"capability": cap, "reason": reason, "run": run}


def list_runs(limit: int = 50, capability: str | None = None) -> list[dict]:
    rows = _repo().list(2000)
    if capability:
        rows = [r for r in rows if r.get("capability") == capability]
    return rows[:limit]


def latest(cap: str) -> dict | None:
    return _last(cap)
