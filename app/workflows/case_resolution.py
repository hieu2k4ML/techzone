"""Autonomous Case Resolution: tự giải quyết một yêu cầu của khách từ đầu đến cuối.

Áp dụng cho: hoàn tiền / trả hàng, đổi sản phẩm, bảo hành sửa chữa, huỷ đơn, đổi địa chỉ giao hàng.
Mỗi yêu cầu là một "ca" (case) có trạng thái và dòng thời gian, kéo dài qua nhiều lượt chat:

  1. Mở ca, xác định đơn (hỏi mã đơn / liệt kê đơn gần đây nếu thiếu).
  2. Xác thực khách và tra đơn (resolve_order: đúng chủ, hoặc SĐT khớp).
  3. Thu thập thông tin còn thiếu (lý do, đã mở hộp chưa, địa chỉ mới).
  4. Counterfactual: mô phỏng mọi phương án hợp chính sách, xếp hạng.
  5. Đề xuất cho khách (ưu tiên phương án khách muốn nếu hợp lệ) và CHỜ khách xác nhận ở lượt sau.
  6. Khách xác nhận -> yêu cầu thao tác qua Action Gateway (quyền + điều kiện + phê duyệt):
     thực thi ngay -> resolved; cần duyệt -> awaiting_approval (nhân viên duyệt trong dashboard); bị chặn -> giải thích lý do.
Toàn bộ quyết định nằm trong code; câu trả lời được soạn bằng mẫu nên vẫn chạy khi LLM lỗi. Supervisor chỉ chuốt văn phong.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime

from app import actions
from app.actions import Actor
from app.config import get_settings
from app.data_store import get_store
from app.persistence import get_persistence
from app.tools.base import ToolContext, ToolError, resolve_order, verification_of
from app.workflows import counterfactual

log = logging.getLogger(__name__)

CASE_TYPES = ("refund", "exchange", "warranty_claim", "cancel_order", "change_address")
REASONS = ("defective", "wrong_item", "damaged_in_shipping", "change_of_mind")
PREFERENCES = ("refund", "exchange", "repair")
TYPE_VI = {"refund": "hoàn tiền / trả hàng", "exchange": "đổi sản phẩm", "warranty_claim": "bảo hành",
           "cancel_order": "huỷ đơn", "change_address": "đổi địa chỉ giao hàng"}
TYPE_PREF = {"refund": "refund", "exchange": "exchange", "warranty_claim": "repair"}
OPTION_PREF = {"refund": "refund", "exchange": "exchange", "warranty_repair": "repair"}
REASON_VI = {"defective": "lỗi nhà sản xuất", "wrong_item": "giao sai / thiếu sản phẩm",
             "damaged_in_shipping": "hư hỏng khi vận chuyển", "change_of_mind": "đổi ý"}
OPEN_STATUSES = ("awaiting_customer", "awaiting_approval")


def _repo():
    return get_persistence().cases


def _ts() -> str:
    return get_settings().now().isoformat(timespec="seconds")


def _vnd(n) -> str:
    return actions.vnd(n)


def _date(iso: str | None) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m/%Y") if iso else "?"
    except ValueError:
        return iso or "?"


# ------------------------------------------------------------------ truy vấn ca
def list_cases(*, user_id: str | None = None, customer_id: str | None = None, status: str | None = None, limit: int = 300) -> list[dict]:
    rows = _repo().list(5000)
    if user_id:
        rows = [r for r in rows if r.get("user_id") == user_id]
    if customer_id:
        rows = [r for r in rows if r.get("customer_id") == customer_id]
    if status:
        wanted = set(status.split(","))
        rows = [r for r in rows if r.get("status") in wanted]
    return rows[:limit]


def open_case_for(user_id: str | None) -> dict | None:
    """Ca đang chờ khách phản hồi của hội thoại (khách có thể tiếp tục ở lượt sau)."""
    if not user_id:
        return None
    return next((c for c in list_cases(user_id=user_id) if c.get("status") == "awaiting_customer"), None)


def action_of(router: dict) -> dict:
    """Chuẩn hoá trường `action` do Router trích xuất (LLM có thể trả thiếu / sai): giá trị lạ bị bỏ."""
    a = router.get("action") or {}
    t = a.get("type") if a.get("type") in CASE_TYPES else "none"
    opened = a.get("opened") if isinstance(a.get("opened"), bool) else None
    return {"type": t, "reason": a.get("reason") if a.get("reason") in REASONS else None, "opened": opened,
            "new_address": (a.get("new_address") or "").strip() or None,
            "preference": a.get("preference") if a.get("preference") in PREFERENCES else None,
            "customer_confirmed": bool(a.get("customer_confirmed"))}


# ------------------------------------------------------------------ workflow
class _Run:
    """Một lượt chạy workflow: gom vết xử lý (hiện ở "Xem suy luận") và cập nhật ca."""

    def __init__(self, state: dict):
        self.state = state
        self.trace: list[dict] = []
        self.ctx = ToolContext(customer_id=state.get("customer_id"), channel_user_id=state.get("channel_user_id"),
                               verification=state.get("verification"))
        self.case: dict | None = None
        self.action_rec: dict | None = None

    def step(self, tool: str, inp: dict, out, ok: bool = True) -> None:
        self.trace.append({"tool": tool, "input": inp, "output": out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str),
                           "is_error": not ok})

    def save(self, event: str, detail=None, **changes) -> dict:
        timeline = [*(self.case.get("timeline") or []), {"at": _ts(), "event": event, "detail": detail}]
        self.case = _repo().update(self.case["case_id"], {**changes, "timeline": timeline, "updated_at": _ts()}) or {**self.case, **changes}
        return self.case

    def result(self, draft: str) -> dict:
        rec = self.action_rec
        return {"draft": draft, "trace": self.trace, "error": None, "case_id": self.case["case_id"] if self.case else None,
                "case_status": self.case.get("status") if self.case else None,
                "action_id": rec["action_id"] if rec else None, "action_status": rec["status"] if rec else None,
                "pending_approval": bool(rec and rec["status"] == "pending_approval"),
                "customer_id": self.ctx.customer_id, "verification": verification_of(self.ctx)}


def run(state: dict) -> dict:
    r = _Run(state)
    router = state.get("router") or {}
    act = action_of(router)
    ent = router.get("entities") or {}
    user_id = state.get("channel_user_id")
    case = open_case_for(user_id)
    ctype = act["type"] if act["type"] != "none" else (case or {}).get("type")
    order_id = (ent.get("order_id") or "").strip().upper() or (case or {}).get("order_id")
    if not ctype:  # Supervisor chỉ gọi workflow khi có yêu cầu thao tác hoặc ca đang mở; phòng trường hợp gọi nhầm
        return {"draft": "", "trace": [], "error": None, "case_id": None, "case_status": None, "action_id": None,
                "action_status": None, "pending_approval": False, "customer_id": state.get("customer_id"), "verification": state.get("verification")}

    # Yêu cầu khác loại hoặc khác đơn với ca đang mở: đóng ca cũ, mở ca mới
    if case and ((act["type"] != "none" and act["type"] != case["type"]) or (ent.get("order_id") and case.get("order_id")
                                                                             and order_id != case["order_id"])):
        _repo().update(case["case_id"], {"status": "closed", "outcome": "superseded", "updated_at": _ts(),
                                         "timeline": [*case.get("timeline", []), {"at": _ts(), "event": "superseded", "detail": "Khách chuyển sang yêu cầu khác"}]})
        case = None
    if not case:
        case = _repo().add({
            "type": ctype, "status": "awaiting_customer", "user_id": user_id, "customer_id": state.get("customer_id"),
            "order_id": order_id or None, "channel": "telegram" if (user_id or "").startswith("tg_") else "web",
            "created_at": _ts(), "updated_at": _ts(), "actions": [], "timeline": [{"at": _ts(), "event": "opened", "detail": TYPE_VI.get(ctype)}],
        })
        r.step("case.open", {"type": ctype}, {"case_id": case["case_id"]})
    else:
        r.step("case.resume", {"case_id": case["case_id"]}, {"status": case["status"], "proposed": case.get("proposed")})
    r.case = case

    # Ghi nhận thông tin khách vừa cung cấp
    learned = {k: act[k] for k in ("reason", "opened", "new_address") if act[k] is not None}
    if act["preference"]:
        learned["preference"] = act["preference"]
    if order_id and order_id != case.get("order_id"):
        learned["order_id"] = order_id
    if learned:
        r.save("info", learned, **learned)

    # 1. Chưa có mã đơn
    if not order_id:
        cid = r.ctx.customer_id
        if cid:
            orders = get_store().orders_of(cid, limit=5)
            r.step("list_my_orders", {}, {"count": len(orders)})
            if orders:
                lines = "\n".join(f"- {o['order_id']}: {o['items'][0]['name']} ({_date(o['created_at'][:10])})" for o in orders)
                r.save("need_info", "order_id", status="awaiting_customer")
                return r.result(f"Dạ để {TYPE_VI.get(ctype, 'xử lý yêu cầu')}, anh/chị cho em biết đơn nào ạ? Các đơn gần đây của anh/chị:\n{lines}")
        r.save("need_info", "order_id", status="awaiting_customer")
        return r.result(f"Dạ để {TYPE_VI.get(ctype, 'xử lý yêu cầu')}, anh/chị cho em xin mã đơn hàng (dạng DHxxxxx)"
                        + ("" if cid else " và số điện thoại đặt hàng") + " ạ.")

    # 2. Xác thực + tra đơn
    try:
        order = resolve_order(r.ctx, order_id, ent.get("phone"))
        r.step("get_order", {"order_id": order_id}, {"status": order["status"], "total": order["total"]})
    except ToolError as e:
        msg = str(e)
        r.step("get_order", {"order_id": order_id}, msg, ok=False)
        r.save("verification_failed", msg[:120], status="awaiting_customer")
        if msg.startswith("NEED_VERIFICATION"):
            return r.result(f"Dạ để xử lý đơn {order_id}, anh/chị cho em xin số điện thoại đã dùng khi đặt hàng để xác thực ạ.")
        if "không thuộc" in msg or "không khớp" in msg:
            return r.result("Dạ em chưa xác thực được đơn hàng này với thông tin của anh/chị. Anh/chị kiểm tra lại mã đơn và số điện thoại đặt hàng giúp em ạ.")
        return r.result(f"Dạ em không tìm thấy đơn {order_id}. Anh/chị kiểm tra lại mã đơn giúp em (dạng DHxxxxx) ạ.")
    if r.ctx.customer_id and r.case.get("customer_id") != r.ctx.customer_id:
        r.save("verified", r.ctx.verification, customer_id=r.ctx.customer_id)
    tags = {"skus": [it["sku"] for it in order["items"]], "carrier": order.get("carrier"), "status": order["status"]}

    confirmed = act["customer_confirmed"] and bool(r.case.get("proposed")) and r.case.get("proposed_turn") != state.get("turn_id")
    if ctype in ("refund", "exchange", "warranty_claim"):
        return _resolve_after_sales(r, order, ctype, confirmed, tags)
    if ctype == "cancel_order":
        return _resolve_cancel(r, order, confirmed, tags)
    if ctype == "change_address":
        return _resolve_address(r, order, confirmed, act, tags)
    r.save("unsupported", ctype, status="closed")
    return r.result("Dạ em đã ghi nhận yêu cầu, nhân viên sẽ hỗ trợ anh/chị thêm ạ.")


def _request(r: _Run, name: str, params: dict) -> dict:
    """Gọi Action Gateway với tư cách bot (đúng khách đã xác thực, đã xác nhận)."""
    actor = Actor.bot("case_resolution", r.ctx.customer_id, verification_of(r.ctx))
    # Bằng chứng ảnh / video khách đã gửi cho đơn: đính kèm vào yêu cầu để người duyệt xem (không ảnh hưởng điều kiện chính sách)
    from app.evidence import service as evidence
    ev_ids = [e["evidence_id"] for e in evidence.for_thread(r.case.get("user_id") or "", params.get("order_id"))
              if e.get("status") != "rejected_file"]
    rec = actions.request(name, {**params, "customer_confirmed": True}, actor,
                          idempotency_key=f"{r.case['case_id']}:{name}:{params.get('order_id')}",
                          links={"case_id": r.case["case_id"], "user_id": r.case.get("user_id"), **({"evidence_ids": ev_ids} if ev_ids else {})})
    r.action_rec = rec
    r.step("action.request", {"action": name, "order_id": params.get("order_id")},
           {"action_id": rec["action_id"], "status": rec["status"], "note": rec.get("note")}, ok=rec["status"] in ("executed", "pending_approval"))
    status = {"executed": "resolved", "pending_approval": "awaiting_approval"}.get(rec["status"], "blocked")
    r.save("action", {"action_id": rec["action_id"], "action": name, "status": rec["status"]},
           status=status, actions=[*(r.case.get("actions") or []), {"action_id": rec["action_id"], "action": name, "status": rec["status"]}],
           **({"resolved_at": _ts()} if status == "resolved" else {}))
    return rec


def _blocked_text(rec: dict) -> str:
    failed = [c["detail"] for c in rec.get("checks") or [] if c.get("blocking", True) and not c.get("ok")]
    return "; ".join(failed) or rec.get("note") or "điều kiện chưa đạt"


def _option_line(i: int, o: dict) -> str:
    when = f"{o['days'][0]}-{o['days'][1]} ngày" if o["days"][1] else "ngay"
    approval = {"agent": ", cần nhân viên duyệt", "admin": ", cần quản trị viên duyệt"}.get(o.get("approval") or "", "")
    return f"{i}. {o['title']}: {o['customer_gets']} (khoảng {when}{approval})."


def _resolve_after_sales(r: _Run, order: dict, ctype: str, confirmed: bool, tags: dict) -> dict:
    case = r.case
    reason = case.get("reason") or ("defective" if ctype == "warranty_claim" else None)
    if order["status"] != "delivered":
        r.save("not_delivered", order["status"], status="closed", outcome="advised", tags=tags)
        sim = counterfactual.simulate(order, situation="cancel_order")
        r.step("counterfactual.simulate", {"order_id": order["order_id"], "situation": "not_delivered"}, {"recommended": sim["recommended"]})
        hint = ("Đơn chưa giao nên anh/chị có thể yêu cầu huỷ đơn" if order["status"] in ("pending", "confirmed")
                else "Đơn đang giao nên anh/chị có thể từ chối nhận hàng khi shipper giao")
        return r.result(f"Dạ đơn {order['order_id']} hiện ở trạng thái chưa giao xong nên chưa áp dụng {TYPE_VI[ctype]}. {hint} ạ.")
    if not reason:
        r.save("need_info", "reason", status="awaiting_customer", tags=tags)
        return r.result(f"Dạ em đã tìm thấy đơn {order['order_id']} ({order['items'][0]['name']}, giao ngày {_date(order.get('delivered_at'))}). "
                        "Anh/chị cho em biết lý do: sản phẩm lỗi do nhà sản xuất, giao sai/thiếu, hư hỏng khi vận chuyển, hay đổi ý không dùng nữa ạ?")
    if reason == "change_of_mind" and case.get("opened") is None:
        r.save("need_info", "opened", status="awaiting_customer", tags=tags)
        return r.result("Dạ sản phẩm anh/chị đã mở hộp / bóc seal chưa ạ? Chính sách hoàn tiền khác nhau giữa hàng còn seal và đã mở hộp.")

    preference = case.get("preference") or TYPE_PREF.get(ctype)
    sim = counterfactual.simulate(order, situation=reason, opened=case.get("opened"), preference=preference)
    feasible = [o for o in sim["options"] if o["feasible"] and o["action"]]
    r.step("counterfactual.simulate", {"order_id": order["order_id"], "situation": reason, "preference": preference},
           {"recommended": sim["recommended"], "options": [(o["key"], o["feasible"], o["score"]) for o in sim["options"]]})
    analysis = {"recommended": sim["recommended"], "options": [{k: o[k] for k in ("key", "title", "feasible", "policy", "customer_gets",
                                                                                   "refund_amount", "days", "approval", "risk", "score", "notes")}
                                                                 for o in sim["options"]]}
    tags = {**tags, "reason": reason}
    if not feasible:
        why = " ".join(n for o in sim["options"] for n in o["notes"][:1])
        r.save("not_eligible", why[:200], status="closed", outcome="not_eligible", analysis=analysis, tags=tags)
        return r.result(f"Dạ em đã kiểm tra đơn {order['order_id']}: {why} Nếu cần, anh/chị bấm chuyển nhân viên để được hỗ trợ thêm ạ.")

    # Ưu tiên phương án khách muốn (lựa chọn mới nhất, hoặc theo loại yêu cầu: hoàn tiền / đổi / bảo hành) nếu hợp chính sách
    pick = next((o for o in feasible if OPTION_PREF.get(o["key"]) == preference), None)
    proposal = pick or next(o for o in feasible if o["key"] == sim["recommended"])
    presented = case.get("presented") or []
    if confirmed and proposal["key"] in presented:
        rec = _request(r, proposal["action"], proposal["action_params"])
        r.save("executed" if rec["status"] == "executed" else rec["status"], proposal["key"], chosen=proposal["key"], analysis=analysis, tags=tags)
        return r.result(_after_sales_outcome(order, proposal, rec))

    lines = "\n".join(_option_line(i + 1, o) for i, o in enumerate(feasible))
    why_first = " (đúng phương án anh/chị mong muốn)" if pick else " (nhanh và thuận lợi nhất theo mô phỏng các phương án)"
    r.save("proposed", proposal["key"], status="awaiting_customer", proposed=proposal["key"], proposed_turn=r.state.get("turn_id"),
           presented=[o["key"] for o in feasible], analysis=analysis, tags=tags)
    return r.result(
        f"Dạ em đã kiểm tra đơn {order['order_id']} ({order['items'][0]['name']}, giao ngày {_date(order.get('delivered_at'))}), "
        f"lý do {REASON_VI[reason]}. Các phương án theo chính sách:\n{lines}\n"
        f"Em đề xuất: {proposal['title']}{why_first}. Anh/chị xác nhận đồng ý (hoặc chọn phương án khác) để em thực hiện ngay ạ.")


def _after_sales_outcome(order: dict, option: dict, rec: dict) -> str:
    st = rec["status"]
    if st == "blocked" or st == "denied":
        return f"Dạ em chưa thực hiện được {option['title'].lower()}: {_blocked_text(rec)}. Anh/chị có thể bấm chuyển nhân viên để được hỗ trợ ạ."
    if st == "failed":
        return "Dạ hệ thống gặp lỗi khi thực hiện, em đã ghi nhận để nhân viên xử lý. Anh/chị bấm chuyển nhân viên nếu cần gấp ạ."
    res = rec.get("result") or {}
    links = rec.get("links") or {}
    if option["key"] == "refund":
        rid = res.get("refund_request_id") or links.get("refund_request_id")
        if st == "pending_approval":
            who = "quản trị viên" if (rec.get("approval") or {}).get("role") == "admin" else "nhân viên"
            return (f"Dạ em đã tạo yêu cầu hoàn {_vnd(rec['facts']['amount'])} cho đơn {order['order_id']} (mã {rid}). "
                    f"Khoản này cần {who} duyệt ({rec['approval']['reason'].lower()}); kết quả sẽ báo ngay trong cuộc trò chuyện này. "
                    "Sau khi duyệt và kho nhận lại hàng, tiền về phương thức thanh toán gốc trong 3-7 ngày làm việc ạ.")
        return (f"Dạ em đã duyệt hoàn {_vnd(res.get('amount'))} cho đơn {order['order_id']} (mã {rid}). Anh/chị gửi trả sản phẩm kèm hộp, "
                "phụ kiện và hoá đơn; tiền về phương thức thanh toán gốc trong 3-7 ngày làm việc sau khi kho nhận hàng ạ.")
    if option["key"] == "exchange":
        if st == "pending_approval":
            return (f"Dạ em đã tạo yêu cầu đổi sản phẩm cho đơn {order['order_id']}; nhân viên sẽ kiểm tra ảnh/video và xác nhận "
                    "trong giờ làm việc ạ. Anh/chị giữ nguyên hộp, tem vận chuyển giúp em.")
        return (f"Dạ em đã tạo phiếu đổi sản phẩm mới {res.get('ticket_id')} cho đơn {order['order_id']}. Anh/chị mang sản phẩm kèm đầy đủ "
                "hộp, phụ kiện đến cửa hàng hoặc gửi về kho; máy mới gửi lại trong khoảng 3-7 ngày ạ.")
    if option["key"] == "warranty_repair":
        return (f"Dạ em đã tạo phiếu bảo hành {res.get('ticket_id')} cho đơn {order['order_id']}. Anh/chị mang máy đến cửa hàng gần nhất "
                "hoặc gửi bảo hành qua bưu điện (TechZone chịu phí 2 chiều); kỹ thuật báo kết quả trong 24 giờ, sửa chữa 7-15 ngày làm việc ạ.")
    return "Dạ em đã ghi nhận và thực hiện yêu cầu ạ."


def _resolve_cancel(r: _Run, order: dict, confirmed: bool, tags: dict) -> dict:
    sim = counterfactual.simulate(order, situation="cancel_order")
    r.step("counterfactual.simulate", {"order_id": order["order_id"], "situation": "cancel_order"},
           {"recommended": sim["recommended"], "options": [(o["key"], o["feasible"]) for o in sim["options"]]})
    analysis = {"recommended": sim["recommended"], "options": [{k: o[k] for k in ("key", "title", "feasible", "customer_gets", "days", "approval", "score")}
                                                                 for o in sim["options"]]}
    if order["status"] not in ("pending", "confirmed"):
        if order["status"] == "shipping":
            lines = "\n".join(_option_line(i + 1, o) for i, o in enumerate(o for o in sim["options"] if o["key"] != "keep"))
            r.save("advised", "shipping", status="closed", outcome="advised", analysis=analysis, tags=tags)
            return r.result(f"Dạ đơn {order['order_id']} đã bàn giao cho đơn vị vận chuyển nên không huỷ được trên hệ thống. Anh/chị có thể:\n{lines}")
        r.save("not_cancellable", order["status"], status="closed", outcome="not_eligible", analysis=analysis, tags=tags)
        return r.result(f"Dạ đơn {order['order_id']} đang ở trạng thái không huỷ được nữa ạ.")
    option = next(o for o in sim["options"] if o["key"] == "cancel")
    if confirmed and "cancel" in (r.case.get("presented") or []):
        rec = _request(r, "order.cancel", {"order_id": order["order_id"], "reason": "Khách yêu cầu huỷ qua chat"})
        r.save("cancel_" + rec["status"], None, chosen="cancel", analysis=analysis, tags=tags)
        if rec["status"] != "executed":
            return r.result(f"Dạ em chưa huỷ được đơn {order['order_id']}: {_blocked_text(rec)}.")
        refund = (rec.get("result") or {}).get("refund")
        if not refund:
            return r.result(f"Dạ em đã huỷ đơn {order['order_id']} thành công. Đơn thanh toán khi nhận hàng nên anh/chị không phải làm gì thêm ạ.")
        if refund["status"] == "pending_approval":
            r.save("refund_pending", refund.get("action_id"), status="awaiting_approval")
            return r.result(f"Dạ em đã huỷ đơn {order['order_id']}. Khoản hoàn {_vnd(refund.get('amount'))} cần nhân viên duyệt vì trên 5.000.000đ "
                            f"(mã {refund.get('refund_request_id')}); sau khi duyệt, tiền về phương thức thanh toán gốc trong 3-7 ngày làm việc ạ.")
        return r.result(f"Dạ em đã huỷ đơn {order['order_id']} và hoàn {_vnd(refund.get('amount'))} (mã {refund.get('refund_request_id')}). "
                        "Tiền về phương thức thanh toán gốc trong 3-7 ngày làm việc ạ.")
    r.save("proposed", "cancel", status="awaiting_customer", proposed="cancel", proposed_turn=r.state.get("turn_id"),
           presented=["cancel"], analysis=analysis, tags=tags)
    return r.result(f"Dạ đơn {order['order_id']} chưa bàn giao vận chuyển nên được huỷ miễn phí. {option['customer_gets']}. "
                    "Anh/chị xác nhận muốn huỷ đơn để em thực hiện ngay ạ?")


def _resolve_address(r: _Run, order: dict, confirmed: bool, act: dict, tags: dict) -> dict:
    if order["status"] not in ("pending", "confirmed"):
        r.save("not_changeable", order["status"], status="closed", outcome="not_eligible", tags=tags)
        return r.result(f"Dạ đơn {order['order_id']} đã bàn giao vận chuyển nên không đổi được địa chỉ trên hệ thống. "
                        f"Anh/chị liên hệ hotline {get_settings().hotline} để được hỗ trợ với đơn vị vận chuyển ạ.")
    addr = r.case.get("new_address")
    if not addr:
        r.save("need_info", "new_address", status="awaiting_customer", tags=tags)
        return r.result("Dạ anh/chị cho em xin địa chỉ giao hàng mới đầy đủ (số nhà, đường, phường/xã, quận/huyện, tỉnh/thành) ạ.")
    changed_now = bool(act["new_address"]) and act["new_address"] != r.case.get("proposed_address")
    if confirmed and not changed_now and r.case.get("proposed") == "change_address":
        rec = _request(r, "order.change_address", {"order_id": order["order_id"], "new_address": addr})
        if rec["status"] == "executed":
            return r.result(f"Dạ em đã cập nhật địa chỉ giao đơn {order['order_id']} thành: {addr} ạ.")
        if rec["status"] == "pending_approval":
            return r.result("Dạ vì anh/chị đang xác thực bằng số điện thoại trong chat, nhân viên sẽ gọi xác nhận trước khi đổi địa chỉ "
                            f"(yêu cầu {rec['action_id']}). Đăng nhập tài khoản thì lần sau đổi được ngay ạ.")
        return r.result(f"Dạ em chưa đổi được địa chỉ: {_blocked_text(rec)}.")
    r.save("proposed", "change_address", status="awaiting_customer", proposed="change_address", proposed_turn=r.state.get("turn_id"),
           proposed_address=addr, presented=["change_address"], tags=tags)
    return r.result(f"Dạ em sẽ đổi địa chỉ giao đơn {order['order_id']} thành: {addr}. Anh/chị xác nhận giúp em nhé?")
