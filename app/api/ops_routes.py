"""AI vận hành (dashboard): Action Gateway (phê duyệt, phân quyền), ca xử lý tự động, counterfactual, cảnh báo chủ động,
phân tích nguyên nhân gốc, lỗ hổng tri thức, nhật ký Supervisor vận hành, semantic cache. Mọi endpoint cần đăng nhập nhân viên."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from app import actions
from app.actions import ActionError, Actor, Conflict, NotFound, PermissionDenied
from app.auth import current_staff, require_admin
from app.capabilities import CAPABILITIES
from app.persistence import get_persistence
from app.schemas import ActionDecision, AlertStatusIn, AskIn, CounterfactualIn, GapStatusIn, NotificationIn, RunIn
from app.semantic_cache import NAMESPACES, get_cache
from app.workflows import case_resolution, knowledge_gaps, ops, proactive

router = APIRouter(prefix="/admin", tags=["ai-ops"], dependencies=[Depends(current_staff)])


def _http(e: ActionError) -> HTTPException:
    code = 404 if isinstance(e, NotFound) else 403 if isinstance(e, PermissionDenied) else 409 if isinstance(e, Conflict) else 400
    return HTTPException(code, str(e))


# ------------------------------------------------------------------ Action Gateway
@router.get("/actions")
def list_actions(status: str | None = None, customer_id: str | None = None, limit: int = Query(200, ge=1, le=1000)):
    return actions.list_actions(status=status, customer_id=customer_id, limit=limit)


@router.get("/actions/{action_id}")
def get_action(action_id: str):
    rec = actions.get_action(action_id)
    if not rec:
        raise HTTPException(404, "Không tìm thấy yêu cầu thao tác")
    return rec


@router.post("/actions/{action_id}/approve")
def approve_action(action_id: str, body: ActionDecision, staff: dict = Depends(current_staff)):
    try:
        return actions.approve(action_id, staff, body.note)
    except ActionError as e:
        raise _http(e) from None


@router.post("/actions/{action_id}/reject")
def reject_action(action_id: str, body: ActionDecision, staff: dict = Depends(current_staff)):
    try:
        return actions.reject(action_id, staff, body.note)
    except ActionError as e:
        raise _http(e) from None


@router.get("/permissions")
def permissions():
    return actions.permission_matrix()


@router.post("/notifications")
def send_notification(body: NotificationIn, staff: dict = Depends(current_staff)):
    """Nhân viên chủ động nhắn khách (vẫn qua gateway: kiểm tra nội dung, giới hạn số lần, đúng dữ liệu của khách)."""
    return actions.request("notification.send", {"customer_id": body.customer_id, "message": body.message, "reason": body.reason or "staff"},
                           Actor.staff(staff))


@router.get("/capabilities")
def capabilities():
    return {"capabilities": CAPABILITIES, "permissions": actions.permission_matrix()}


# ------------------------------------------------------------------ ca xử lý tự động
@router.get("/cases")
def list_cases(status: str | None = None, user_id: str | None = None, customer_id: str | None = None,
               limit: int = Query(200, ge=1, le=1000)):
    return case_resolution.list_cases(status=status, user_id=user_id, customer_id=customer_id, limit=limit)


@router.get("/cases/{case_id}")
def get_case(case_id: str):
    case = get_persistence().cases.get(case_id)
    if not case:
        raise HTTPException(404, "Không tìm thấy ca")
    return {**case, "action_records": [a for a in (actions.get_action(x["action_id"]) for x in case.get("actions") or []) if a]}


@router.post("/counterfactual")
def counterfactual(body: CounterfactualIn, staff: dict = Depends(current_staff)):
    run = ops.run_capability("counterfactual", trigger="manual", reason=f"{staff['username']} so sánh phương án cho đơn {body.order_id.upper()}",
                             by=staff["username"], order_id=body.order_id.upper(), situation=body.situation, opened=body.opened,
                             preference=body.preference)
    if run.get("status") != "done":
        raise HTTPException(404 if "Không tìm thấy" in (run.get("error") or "") else 400, run.get("error") or "Không mô phỏng được")
    return run


# ------------------------------------------------------------------ chủ động
@router.get("/alerts")
def list_alerts(status: str | None = None, limit: int = Query(300, ge=1, le=2000)):
    return proactive.list_alerts(status=status, limit=limit)


@router.post("/alerts/scan")
def scan_alerts(staff: dict = Depends(current_staff)):
    return ops.run_capability("proactive_support", trigger="manual", reason=f"{staff['username']} bấm quét chủ động", by=staff["username"])


@router.post("/alerts/{alert_id}/status")
def alert_status(alert_id: str, body: AlertStatusIn, staff: dict = Depends(current_staff)):
    row = proactive.set_status(alert_id, body.status, staff["username"], body.note)
    if not row:
        raise HTTPException(404, "Không tìm thấy cảnh báo")
    return row


# ------------------------------------------------------------------ nguyên nhân gốc
@router.post("/rca/run")
def run_rca(body: RunIn, staff: dict = Depends(current_staff)):
    return ops.run_capability("root_cause", trigger="manual", reason=f"{staff['username']} yêu cầu phân tích", by=staff["username"], days=body.days)


@router.get("/rca/latest")
def latest_rca():
    return ops.latest("root_cause")


# ------------------------------------------------------------------ lỗ hổng tri thức
@router.get("/knowledge-gaps")
def list_gaps(status: str | None = None):
    return knowledge_gaps.list_gaps(status=status)


@router.post("/knowledge-gaps/discover")
def discover_gaps(body: RunIn, staff: dict = Depends(current_staff)):
    return ops.run_capability("knowledge_gaps", trigger="manual", reason=f"{staff['username']} yêu cầu tìm lỗ hổng", by=staff["username"],
                              days=body.days)


@router.patch("/knowledge-gaps/{gap_id}")
def gap_status(gap_id: str, body: GapStatusIn, staff: dict = Depends(current_staff)):
    row = knowledge_gaps.set_status(gap_id, body.status, staff["username"], body.note)
    if not row:
        raise HTTPException(404, "Không tìm thấy lỗ hổng")
    return row


# ------------------------------------------------------------------ Supervisor vận hành
@router.get("/ops/runs")
def ops_runs(limit: int = Query(50, ge=1, le=500), capability: str | None = None):
    return ops.list_runs(limit=limit, capability=capability)


@router.get("/ops/signals")
def ops_signals():
    """Xem trước: tín hiệu hiện tại và Supervisor SẼ quyết định gì (không chạy)."""
    sig = ops.signals()
    return {"signals": sig, "decisions": ops.decide(sig=sig)}


@router.post("/ops/cycle")
def ops_cycle(staff: dict = Depends(current_staff)):
    return ops.run_cycle(trigger="manual", by=staff["username"])


@router.post("/ops/ask")
def ops_ask(body: AskIn, staff: dict = Depends(current_staff)):
    return ops.ask(body.goal, staff)


# ------------------------------------------------------------------ semantic cache
@router.get("/cache")
def cache_stats(namespace: str | None = None):
    c = get_cache()
    since = datetime.now(timezone.utc) - timedelta(days=7)
    turns = get_persistence().analytics.turns_since(since)
    hits = sum(bool(t.get("cache_hit")) for t in turns)
    try:
        top = c.store.top(namespace, 20)
    except Exception:
        top = []
    return {**c.stats(), "turns_7d": len(turns), "hits_7d": hits, "hit_rate_7d": round(hits / len(turns), 4) if turns else 0.0,
            "top": [{k: r.get(k) for k in ("id", "namespace", "question", "answer", "hits", "created_at", "last_hit_at")} for r in top]}


@router.delete("/cache", dependencies=[Depends(require_admin)])
def cache_clear(namespace: str | None = None):
    if namespace and namespace not in NAMESPACES:
        raise HTTPException(400, f"Namespace không hợp lệ: {namespace}")
    return {"deleted": get_cache().clear(namespace)}
