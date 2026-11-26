"""Action Gateway: mọi thao tác có tác động thật đi qua một cổng duy nhất.

Thao tác (hoàn tiền, huỷ đơn, đổi địa chỉ, đổi sản phẩm, bảo hành, cập nhật trạng thái đơn, gửi thông báo) khai báo bằng
ActionSpec gồm 4 phần, tất cả viết bằng code (LLM không quyết định được):

1. Quyền yêu cầu: loại tác nhân nào được yêu cầu thao tác: bot (AI agent/workflow), staff (nhân viên), system (tác vụ tự động).
   Ví dụ bot KHÔNG được gửi thông báo chủ động; hệ thống chỉ được đề xuất, không tự gửi.
2. Điều kiện: kiểm tra ngay trước khi thực thi (đơn tồn tại, đúng chủ, khách đã xác nhận, đúng chính sách, trạng thái hợp lệ,
   không trùng, không vượt hạn mức...). Điều kiện chặn không đạt -> blocked, không thực thi.
3. Phê duyệt: tự động / cần nhân viên / cần quản trị viên, tính theo số tiền, mức xác thực của khách và rủi ro.
   Khi duyệt: kiểm tra lại toàn bộ điều kiện (tình trạng có thể đã đổi), không tự duyệt yêu cầu do chính mình tạo,
   hai người duyệt cùng lúc thì chỉ một người thành công.
4. Thực thi + nhật ký: mọi bước (yêu cầu, kiểm tra, duyệt/từ chối, thực thi, lỗi) ghi vào `history` của bản ghi.

Trạng thái: denied (không có quyền) | blocked (điều kiện không đạt) | pending_approval | executing | executed | failed |
rejected | cancelled.
"""
from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

from app.config import get_settings
from app.data_store import get_store
from app.persistence import get_persistence
from app.policies.refund import DEFECT_WINDOW_DAYS, REVIEW_THRESHOLD_VND, SHORT_WINDOW_DAYS, check_eligibility

log = logging.getLogger(__name__)

ROLE_RANK = {"agent": 1, "admin": 2}
ROLE_VI = {"agent": "nhân viên", "admin": "quản trị viên"}
ACTIVE_REFUND = {"pending_human_review", "approved_pending_return"}
FINAL = {"denied", "blocked", "executed", "failed", "rejected", "cancelled"}
REFUND_REASONS = {"defective", "wrong_item", "damaged_in_shipping", "change_of_mind", "order_cancelled"}

# Luồng trạng thái đơn hàng hợp lệ (nhân viên cập nhật trong dashboard)
ORDER_FLOW = {"pending": {"confirmed", "cancelled"}, "confirmed": {"shipping", "cancelled"},
              "shipping": {"delivered", "cancelled"}, "delivered": set(), "cancelled": set()}


class ActionError(Exception):
    """Lỗi nghiệp vụ của gateway (thông báo tiếng Việt, hiển thị được cho nhân viên)."""


class PermissionDenied(ActionError):
    pass


class NotFound(ActionError):
    pass


class Conflict(ActionError):
    pass


# ------------------------------------------------------------------ tác nhân, điều kiện, phê duyệt
@dataclass
class Actor:
    kind: str                         # bot | staff | system
    id: str                           # tên agent/workflow, username nhân viên, tên tác vụ hệ thống
    role: str | None = None           # nhân viên: agent | admin
    customer_id: str | None = None    # bot: khách đã xác thực trong phiên
    verification: str | None = None   # bot: account | telegram | phone
    name: str | None = None

    @classmethod
    def staff(cls, staff: dict) -> "Actor":
        return cls("staff", staff["username"], role=staff.get("role"), name=staff.get("name"))

    @classmethod
    def bot(cls, agent: str, customer_id: str | None, verification: str | None) -> "Actor":
        return cls("bot", agent, customer_id=customer_id, verification=verification)

    @classmethod
    def system(cls, task: str) -> "Actor":
        return cls("system", task)

    @property
    def label(self) -> str:
        return f"{self.kind}:{self.id}"

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    blocking: bool = True


@dataclass
class Approval:
    mode: str                 # auto | required
    role: str | None = None   # vai trò tối thiểu để duyệt: agent | admin
    reason: str = ""


@dataclass
class Evaluation:
    checks: list[Check]
    facts: dict


@dataclass
class ActionSpec:
    name: str
    title: str
    description: str
    requesters: frozenset[str]
    evaluate: Callable[[dict, Actor, datetime], Evaluation]
    approval: Callable[[dict, dict, Actor], Approval]
    execute: Callable[[dict, dict, Actor | None, dict], dict]
    summary: Callable[[dict, dict], str]
    risk: Callable[[dict, dict, Actor], str] = lambda p, f, a: "low"
    on_pending: Callable[[dict, dict, dict], dict] | None = None   # tạo bản ghi chờ duyệt đi kèm (vd. yêu cầu hoàn tiền)
    on_reject: Callable[[dict, dict, str], None] | None = None     # dọn bản ghi đi kèm khi bị từ chối / bị chặn lúc duyệt
    policy: dict = field(default_factory=dict)                     # mô tả quyền + phê duyệt cho bảng phân quyền


SPECS: dict[str, ActionSpec] = {}


def register(spec: ActionSpec) -> ActionSpec:
    SPECS[spec.name] = spec
    return spec


# ------------------------------------------------------------------ tiện ích
def _repo():
    return get_persistence().actions


def _now() -> datetime:
    return get_settings().now()


def _ts() -> str:
    return _now().isoformat(timespec="seconds")


def vnd(n: int | float | None) -> str:
    return f"{int(n or 0):,}".replace(",", ".") + "đ"


def _event(event: str, by: str, detail: Any = None) -> dict:
    return {"at": _ts(), "event": event, "by": by, "detail": detail}


def _order(order_id: str | None) -> dict | None:
    return get_store().get_order(order_id) if order_id else None


def _prepaid(order: dict) -> bool:
    """Khách đã trả tiền trước (huỷ / trả hàng thì phải hoàn tiền). Đơn chuyển khoản đặt trên web mà chưa chuyển tiền thì không."""
    if order.get("payment_status") == "awaiting_payment":
        return False
    return (order.get("payment_method") or "").strip().lower() not in ("", "cod")


def _days_since(iso: str | None, now: datetime) -> int | None:
    if not iso:
        return None
    try:
        return (now - datetime.fromisoformat(iso).replace(tzinfo=None)).days
    except ValueError:
        return None


def _owner_check(order: dict, actor: Actor) -> Check:
    if actor.kind != "bot":
        return Check("ownership", True, "Nhân viên / hệ thống thao tác thay khách")
    if not actor.customer_id:
        return Check("ownership", False, "Khách chưa xác thực (cần đăng nhập hoặc SĐT đặt hàng)")
    ok = order["customer_id"] == actor.customer_id
    return Check("ownership", ok, "Đơn thuộc khách đang chat" if ok else "Đơn không thuộc khách đang chat")


def _confirm_check(params: dict, actor: Actor) -> list[Check]:
    if actor.kind != "bot":
        return []
    ok = bool(params.get("customer_confirmed"))
    return [Check("customer_confirmed", ok, "Khách đã xác nhận rõ ràng" if ok else "Khách chưa xác nhận đồng ý thao tác")]


def _exists(order: dict | None, order_id: str | None) -> Check:
    return Check("order_exists", bool(order), f"Đơn {order['order_id']} tồn tại" if order else f"Không tìm thấy đơn {order_id}")


def _admin_threshold() -> int:
    return get_settings().approval_admin_threshold_vnd


def _tracking(order: dict, event: str) -> list[dict]:
    return [*order.get("tracking_events", []), {"time": _ts(), "event": event}]


# ------------------------------------------------------------------ 1. hoàn tiền
def _refund_eval(p: dict, actor: Actor, now: datetime) -> Evaluation:
    order = _order(p.get("order_id"))
    checks = [_exists(order, p.get("order_id"))]
    if not order:
        return Evaluation(checks, {})
    checks += [_owner_check(order, actor), *_confirm_check(p, actor)]
    reason = p.get("reason")
    if reason not in REFUND_REASONS:
        checks.append(Check("reason", False, f"Lý do hoàn tiền không hợp lệ: {reason}"))
        return Evaluation(checks, {"order_id": order["order_id"], "customer_id": order["customer_id"]})
    if reason == "order_cancelled":
        ok = order["status"] == "cancelled" and _prepaid(order) and order.get("refund_status") != "refunded"
        amount = order["total"] if ok else 0
        decision = "eligible" if amount <= REVIEW_THRESHOLD_VND else "needs_review"
        reasons = ["Đơn đã huỷ trước khi giao và đã thanh toán trước: hoàn 100%."] if ok else \
            ["Chỉ hoàn sau huỷ cho đơn đã huỷ, đã thanh toán trước và chưa hoàn tiền."]
        next_steps = ["Tiền hoàn về phương thức thanh toán gốc trong 3-7 ngày làm việc."]
        checks.append(Check("policy", ok, reasons[0]))
    else:
        res = check_eligibility(order, reason, now, opened=bool(p.get("opened")), skus=p.get("skus"))
        amount, decision, reasons, next_steps = res.refund_amount, res.decision, res.reasons, res.next_steps
        checks.append(Check("policy", res.decision != "not_eligible", "; ".join(res.reasons)))
    me = p.get("_self")  # khi duyệt: bỏ qua bản ghi hoàn tiền "chờ duyệt" của chính yêu cầu này
    dup = [r for r in get_store().list_refund_requests(2000)
           if r.get("order_id") == order["order_id"] and r.get("status") in ACTIVE_REFUND and (me is None or r.get("action_id") != me)]
    checks.append(Check("no_duplicate", not dup, "Chưa có yêu cầu hoàn tiền nào đang xử lý cho đơn này" if not dup
                        else f"Đơn đã có yêu cầu hoàn tiền {dup[0]['request_id']} đang xử lý"))
    checks.append(Check("amount_within_order", 0 <= amount <= order["total"],
                        f"Số tiền hoàn {vnd(amount)} không vượt tổng đơn {vnd(order['total'])}"))
    return Evaluation(checks, {"order_id": order["order_id"], "customer_id": order["customer_id"], "amount": amount,
                               "decision": decision, "reasons": reasons, "next_steps": next_steps,
                               "payment_method": order.get("payment_method"), "order_total": order["total"]})


def _refund_approval(p: dict, f: dict, actor: Actor) -> Approval:
    if f.get("decision") == "eligible":
        return Approval("auto", None, f"Đủ điều kiện theo chính sách và không quá {vnd(REVIEW_THRESHOLD_VND)}")
    amount = f.get("amount", 0)
    role = "admin" if amount > _admin_threshold() else "agent"
    why = ("Giao sai / hư hỏng vận chuyển: nhân viên cần kiểm tra ảnh, video" if p.get("reason") in ("wrong_item", "damaged_in_shipping")
           else f"Số tiền {vnd(amount)} trên {vnd(REVIEW_THRESHOLD_VND)}")
    if role == "admin":
        why += f"; trên {vnd(_admin_threshold())} phải do quản trị viên duyệt"
    return Approval("required", role, why)


def _refund_record(p: dict, f: dict, rec: dict, status: str) -> dict:
    return {"order_id": f["order_id"], "customer_id": f["customer_id"], "reason": p.get("reason"), "opened": bool(p.get("opened")),
            "skus": p.get("skus"), "amount": f["amount"], "decision": f["decision"], "status": status,
            "created_at": rec.get("created_at") or _ts(), "action_id": rec["action_id"],
            "requested_by": (rec.get("requested_by") or {}).get("id"), "case_id": (rec.get("links") or {}).get("case_id")}


def _refund_pending(p: dict, f: dict, rec: dict) -> dict:
    req = get_store().add_refund_request(_refund_record(p, f, rec, "pending_human_review"))
    return {"refund_request_id": req["request_id"]}


def _refund_execute(p: dict, f: dict, approver: Actor | None, rec: dict) -> dict:
    store = get_store()
    rid = (rec.get("links") or {}).get("refund_request_id")
    who = approver.id if approver else "auto"
    if rid:
        r = store.update_refund_request(rid, status="approved_pending_return", decided_by=who, staff_note=rec.get("staff_note"))
    else:
        r = store.add_refund_request({**_refund_record(p, f, rec, "approved_pending_return"), "decided_by": who})
    return {"refund_request_id": r["request_id"], "status": r["status"], "amount": r["amount"],
            "_links": {"refund_request_id": r["request_id"]}}


def _refund_reject(rec: dict, staff: dict, why: str) -> None:
    rid = (rec.get("links") or {}).get("refund_request_id")
    if rid:
        get_store().update_refund_request(rid, status="rejected", decided_by=staff.get("username", "gateway"), staff_note=why)


register(ActionSpec(
    "refund.create", "Hoàn tiền", "Tạo yêu cầu hoàn tiền cho đơn hàng theo chính sách đổi trả.",
    frozenset({"bot", "staff", "system"}), _refund_eval, _refund_approval, _refund_execute,
    summary=lambda p, f: f"Hoàn {vnd(f.get('amount'))} cho đơn {f.get('order_id') or p.get('order_id')} ({p.get('reason')})",
    risk=lambda p, f, a: "high" if f.get("amount", 0) > _admin_threshold() else "medium" if f.get("decision") != "eligible" else "low",
    on_pending=_refund_pending, on_reject=_refund_reject,
    policy={"bot": "Yêu cầu khi khách đã xác thực và xác nhận", "staff": "Yêu cầu", "system": "Chỉ hoàn sau khi huỷ đơn đã trả trước",
            "approval": f"Tự động nếu đủ điều kiện và ≤ {vnd(REVIEW_THRESHOLD_VND)}; nhân viên duyệt khi cần kiểm tra hoặc trên mức đó; "
                        "quản trị viên duyệt khi trên ngưỡng quản trị"},
))


def _chain_refund_after_cancel(order: dict, parent: dict) -> dict | None:
    """Đơn trả trước bị huỷ: tự yêu cầu hoàn tiền (vẫn qua gateway: ≤ 5 triệu tự động, lớn hơn chờ duyệt)."""
    if not _prepaid(order):
        return None
    plinks = parent.get("links") or {}
    child = request("refund.create", {"order_id": order["order_id"], "reason": "order_cancelled"}, Actor.system("order_cancel"),
                    idempotency_key=f"refund-after-cancel:{order['order_id']}",
                    links={"parent_action": parent["action_id"], "case_id": plinks.get("case_id"), "user_id": plinks.get("user_id")})
    return {"action_id": child["action_id"], "status": child["status"], "amount": (child.get("facts") or {}).get("amount"),
            "refund_request_id": (child.get("links") or {}).get("refund_request_id")
            or (child.get("result") or {}).get("refund_request_id")}


# ------------------------------------------------------------------ 2. huỷ đơn
def _cancel_eval(p: dict, actor: Actor, now: datetime) -> Evaluation:
    order = _order(p.get("order_id"))
    checks = [_exists(order, p.get("order_id"))]
    if not order:
        return Evaluation(checks, {})
    checks += [_owner_check(order, actor), *_confirm_check(p, actor)]
    allowed = {"pending", "confirmed"} | ({"shipping"} if actor.kind == "staff" else set())
    ok = order["status"] in allowed
    detail = ("Đơn chưa bàn giao vận chuyển: được huỷ miễn phí" if order["status"] in ("pending", "confirmed")
              else "Đơn đang giao (nhân viên huỷ cần quản trị viên duyệt)" if ok
              else "Đơn đang giao: khách có thể từ chối nhận hàng" if order["status"] == "shipping"
              else f"Đơn ở trạng thái '{order['status']}' không huỷ được")
    checks.append(Check("cancellable_status", ok, detail))
    return Evaluation(checks, {"order_id": order["order_id"], "customer_id": order["customer_id"], "status": order["status"],
                               "prepaid": _prepaid(order), "refund_amount": order["total"] if _prepaid(order) else 0,
                               "payment_method": order.get("payment_method")})


def _cancel_approval(p: dict, f: dict, actor: Actor) -> Approval:
    if f.get("status") == "shipping" and actor.role != "admin":
        return Approval("required", "admin", "Huỷ đơn đang trên đường giao cần quản trị viên duyệt")
    return Approval("auto", None, "Đơn chưa bàn giao vận chuyển: huỷ miễn phí theo chính sách" if f.get("status") != "shipping"
                    else "Quản trị viên huỷ đơn đang giao")


def _cancel_execute(p: dict, f: dict, approver: Actor | None, rec: dict) -> dict:
    order = _order(f["order_id"])
    if order["status"] == "cancelled":
        raise ActionError("Đơn đã bị huỷ trước đó")
    by = (approver or Actor(**rec["requested_by"])).label
    updated = get_persistence().orders.update(order["order_id"], {
        "status": "cancelled", "cancelled_by": by, "cancel_reason": p.get("reason"),
        "tracking_events": _tracking(order, "Đơn hàng đã huỷ" + (f" ({p['reason']})" if p.get("reason") else ""))})
    if order["status"] in ("pending", "confirmed"):  # hàng chưa rời kho: trả lại tồn kho đã giữ (đơn đặt trên web)
        from app.checkout import restock
        restock(updated)
    refund = _chain_refund_after_cancel(updated, rec)
    return {"order_id": order["order_id"], "status": "cancelled", "refund": refund}


register(ActionSpec(
    "order.cancel", "Huỷ đơn", "Huỷ đơn hàng chưa giao; đơn trả trước được tự yêu cầu hoàn tiền qua gateway.",
    frozenset({"bot", "staff"}), _cancel_eval, _cancel_approval, _cancel_execute,
    summary=lambda p, f: f"Huỷ đơn {f.get('order_id') or p.get('order_id')}" + (f", hoàn {vnd(f.get('refund_amount'))}" if f.get("prepaid") else ""),
    risk=lambda p, f, a: "medium" if f.get("status") == "shipping" else "low",
    policy={"bot": "Yêu cầu khi đơn chưa giao, khách đã xác thực và xác nhận", "staff": "Yêu cầu (kể cả đơn đang giao)", "system": "Không",
            "approval": "Tự động khi đơn chưa bàn giao vận chuyển; đơn đang giao cần quản trị viên"},
))


# ------------------------------------------------------------------ 3. đổi địa chỉ giao hàng
MAX_ADDRESS_CHANGES = 2


def _address_eval(p: dict, actor: Actor, now: datetime) -> Evaluation:
    order = _order(p.get("order_id"))
    checks = [_exists(order, p.get("order_id"))]
    if not order:
        return Evaluation(checks, {})
    checks += [_owner_check(order, actor), *_confirm_check(p, actor)]
    checks.append(Check("not_shipped", order["status"] in ("pending", "confirmed"),
                        "Đơn chưa bàn giao vận chuyển" if order["status"] in ("pending", "confirmed")
                        else f"Đơn đã '{order['status']}', không đổi được địa chỉ"))
    addr = (p.get("new_address") or "").strip()
    ok = len(addr) >= 10 and bool(re.search(r"\d", addr)) and ("," in addr or len(addr.split()) >= 4)
    checks.append(Check("address_valid", ok, "Địa chỉ đủ chi tiết (số nhà, đường, phường/quận)" if ok
                        else "Địa chỉ mới chưa đủ chi tiết (cần số nhà, đường, phường/quận, tỉnh/thành)"))
    n = len(order.get("address_history") or [])
    checks.append(Check("change_limit", n < MAX_ADDRESS_CHANGES, f"Đã đổi địa chỉ {n}/{MAX_ADDRESS_CHANGES} lần"))
    return Evaluation(checks, {"order_id": order["order_id"], "customer_id": order["customer_id"], "new_address": addr,
                               "verification": actor.verification})


def _address_approval(p: dict, f: dict, actor: Actor) -> Approval:
    if actor.kind == "staff":
        return Approval("auto", None, "Nhân viên cập nhật")
    if actor.verification in ("account", "telegram"):
        return Approval("auto", None, "Khách đã đăng nhập tài khoản / xác thực qua Telegram, đơn chưa giao")
    return Approval("required", "agent", "Khách chỉ xác thực bằng SĐT gõ trong chat: nhân viên gọi xác nhận trước khi đổi địa chỉ")


def _address_execute(p: dict, f: dict, approver: Actor | None, rec: dict) -> dict:
    order = _order(f["order_id"])
    if order["status"] not in ("pending", "confirmed"):
        raise ActionError("Đơn đã bàn giao vận chuyển, không đổi được địa chỉ")
    by = (approver or Actor(**rec["requested_by"])).label
    hist = [*(order.get("address_history") or []), {"at": _ts(), "from": order.get("shipping_address"), "to": f["new_address"], "by": by}]
    get_persistence().orders.update(order["order_id"], {"shipping_address": f["new_address"], "address_history": hist,
                                                        "tracking_events": _tracking(order, "Cập nhật địa chỉ giao hàng")})
    return {"order_id": order["order_id"], "new_address": f["new_address"]}


register(ActionSpec(
    "order.change_address", "Đổi địa chỉ giao hàng", "Cập nhật địa chỉ giao của đơn chưa bàn giao vận chuyển.",
    frozenset({"bot", "staff"}), _address_eval, _address_approval, _address_execute,
    summary=lambda p, f: f"Đổi địa chỉ giao đơn {f.get('order_id') or p.get('order_id')}",
    risk=lambda p, f, a: "medium" if a.kind == "bot" and a.verification not in ("account", "telegram") else "low",
    policy={"bot": "Yêu cầu khi đơn chưa giao, khách đã xác thực và xác nhận", "staff": "Yêu cầu", "system": "Không",
            "approval": "Tự động nếu khách đăng nhập tài khoản hoặc xác thực Telegram; chỉ xác thực SĐT trong chat thì nhân viên duyệt"},
))


# ------------------------------------------------------------------ 4. cập nhật trạng thái đơn (nhân viên)
def _status_eval(p: dict, actor: Actor, now: datetime) -> Evaluation:
    order = _order(p.get("order_id"))
    checks = [_exists(order, p.get("order_id"))]
    if not order:
        return Evaluation(checks, {})
    target = p.get("status")
    ok = target in ORDER_FLOW.get(order["status"], set())
    checks.append(Check("transition", ok, f"Chuyển '{order['status']}' -> '{target}'" + ("" if ok else " không hợp lệ")))
    if target == "shipping":
        checks.append(Check("carrier", bool(p.get("carrier")), "Có đơn vị vận chuyển" if p.get("carrier") else "Cần đơn vị vận chuyển khi chuyển sang đang giao"))
        paid = order.get("payment_status") != "awaiting_payment"
        checks.append(Check("paid", paid, "Đã thanh toán hoặc thu khi nhận hàng" if paid
                            else "Đơn chuyển khoản chưa nhận được tiền: xác nhận thanh toán trước khi giao"))
    return Evaluation(checks, {"order_id": order["order_id"], "customer_id": order["customer_id"], "from": order["status"], "to": target,
                               "prepaid": _prepaid(order)})


def _status_approval(p: dict, f: dict, actor: Actor) -> Approval:
    if f.get("to") == "cancelled" and f.get("from") == "shipping" and actor.role != "admin":
        return Approval("required", "admin", "Huỷ đơn đang trên đường giao cần quản trị viên duyệt")
    return Approval("auto", None, "Chuyển trạng thái hợp lệ")


def _status_execute(p: dict, f: dict, approver: Actor | None, rec: dict) -> dict:
    order = _order(f["order_id"])
    target = f["to"]
    if target not in ORDER_FLOW.get(order["status"], set()):
        raise ActionError(f"Không chuyển được từ '{order['status']}' sang '{target}'")
    by = (approver or Actor(**rec["requested_by"])).id
    now = _now()
    changes: dict = {"status": target, "updated_by": by}
    if target == "shipping":
        changes.update(carrier=p.get("carrier"), tracking_no=p.get("tracking_no"),
                       estimated_delivery=(now + timedelta(days=3)).date().isoformat())
        event = f"Đã bàn giao cho {p.get('carrier')}" + (f" (mã vận đơn {p['tracking_no']})" if p.get("tracking_no") else "")
    elif target == "delivered":
        changes["delivered_at"] = now.isoformat(timespec="seconds")
        event = "Giao hàng thành công"
    elif target == "confirmed":
        event = "Đơn hàng đã được xác nhận"
    else:
        event = "Đơn hàng đã huỷ"
    changes["tracking_events"] = _tracking(order, event)
    updated = get_persistence().orders.update(order["order_id"], changes)
    out = {"order_id": order["order_id"], "status": target}
    if target == "cancelled":
        if order["status"] in ("pending", "confirmed"):
            from app.checkout import restock
            restock(updated)
        out["refund"] = _chain_refund_after_cancel(updated, rec)
    return out


register(ActionSpec(
    "order.update_status", "Cập nhật trạng thái đơn", "Nhân viên chuyển trạng thái đơn theo luồng xác nhận → đang giao → đã giao / huỷ.",
    frozenset({"staff"}), _status_eval, _status_approval, _status_execute,
    summary=lambda p, f: f"Đơn {f.get('order_id') or p.get('order_id')}: {f.get('from', '?')} → {p.get('status')}",
    risk=lambda p, f, a: "medium" if f.get("to") == "cancelled" else "low",
    policy={"bot": "Không", "staff": "Yêu cầu", "system": "Không",
            "approval": "Tự động theo luồng hợp lệ; nhân viên huỷ đơn đang giao cần quản trị viên"},
))


# ------------------------------------------------------------------ 5. đổi sản phẩm / 6. bảo hành
def _ticket_exists(order_id: str, kind: str) -> dict | None:
    return next((t for t in get_store().list_tickets(2000)
                 if t.get("type") == kind and t.get("order_id") == order_id and t.get("status") != "resolved"), None)


def _delivered_eval(p: dict, actor: Actor, now: datetime, kind: str) -> tuple[list[Check], dict | None, int | None]:
    order = _order(p.get("order_id"))
    checks = [_exists(order, p.get("order_id"))]
    if not order:
        return checks, None, None
    checks += [_owner_check(order, actor), *_confirm_check(p, actor)]
    delivered = order["status"] == "delivered"
    checks.append(Check("delivered", delivered, "Đơn đã giao" if delivered else f"Đơn ở trạng thái '{order['status']}', chưa giao"))
    dup = _ticket_exists(order["order_id"], kind)
    checks.append(Check("no_duplicate", not dup, "Chưa có phiếu cùng loại đang mở" if not dup else f"Đã có phiếu {dup['ticket_id']} đang xử lý"))
    return checks, order, _days_since(order.get("delivered_at"), now)


def _exchange_eval(p: dict, actor: Actor, now: datetime) -> Evaluation:
    checks, order, days = _delivered_eval(p, actor, now, "exchange")
    if not order:
        return Evaluation(checks, {})
    reason = p.get("reason")
    window = DEFECT_WINDOW_DAYS if reason == "defective" else SHORT_WINDOW_DAYS if reason in ("wrong_item", "damaged_in_shipping") else None
    ok = window is not None and days is not None and days <= window
    checks.append(Check("policy", ok, f"Đổi do {reason} trong {window} ngày (đã giao {days} ngày)" if window
                        else "Chỉ đổi sản phẩm khi lỗi nhà sản xuất, giao sai hoặc hư hỏng vận chuyển"))
    items = [it for it in order["items"] if not p.get("skus") or it["sku"] in p["skus"]]
    return Evaluation(checks, {"order_id": order["order_id"], "customer_id": order["customer_id"], "reason": reason, "days": days,
                               "skus": [it["sku"] for it in items], "value": sum(it["qty"] * it["unit_price"] for it in items)})


def _exchange_execute(p: dict, f: dict, approver: Actor | None, rec: dict) -> dict:
    t = get_store().add_ticket({
        "type": "exchange", "status": "open", "priority": "high", "order_id": f["order_id"], "customer_id": f["customer_id"],
        "skus": f["skus"], "reason": f["reason"], "action_id": rec["action_id"], "case_id": (rec.get("links") or {}).get("case_id"),
        "summary": f"Đổi sản phẩm mới cho đơn {f['order_id']} ({f['reason']})", "created_at": _ts()})
    return {"ticket_id": t["ticket_id"], "_links": {"ticket_id": t["ticket_id"]}}


register(ActionSpec(
    "exchange.request", "Đổi sản phẩm", "Tạo phiếu đổi sản phẩm mới cho kho theo chính sách đổi trả.",
    frozenset({"bot", "staff"}), _exchange_eval,
    lambda p, f, a: Approval("auto", None, "Lỗi nhà sản xuất trong 30 ngày") if f.get("reason") == "defective"
    else Approval("required", "agent", "Giao sai / hư hỏng vận chuyển: nhân viên kiểm tra ảnh, video trước"),
    _exchange_execute,
    summary=lambda p, f: f"Đổi sản phẩm mới cho đơn {f.get('order_id') or p.get('order_id')}",
    risk=lambda p, f, a: "low" if f.get("reason") == "defective" else "medium",
    policy={"bot": "Yêu cầu khi khách đã xác thực và xác nhận", "staff": "Yêu cầu", "system": "Không",
            "approval": "Tự động khi lỗi nhà sản xuất trong 30 ngày; giao sai / hư hỏng vận chuyển cần nhân viên kiểm tra"},
))


def _warranty_eval(p: dict, actor: Actor, now: datetime) -> Evaluation:
    checks, order, days = _delivered_eval(p, actor, now, "warranty")
    if not order:
        return Evaluation(checks, {})
    products = get_store().products
    items = [it for it in order["items"] if not p.get("skus") or it["sku"] in p["skus"]]
    months = min((products.get(it["sku"], {}).get("warranty_months") or 0) for it in items) if items else 0
    ok = bool(items) and days is not None and months > 0 and days <= months * 30
    checks.append(Check("in_warranty", ok, f"Còn bảo hành ({days} ngày / {months} tháng)" if ok else f"Hết hoặc không có bảo hành ({months} tháng)"))
    return Evaluation(checks, {"order_id": order["order_id"], "customer_id": order["customer_id"], "skus": [it["sku"] for it in items],
                               "warranty_months": months, "days": days})


def _warranty_execute(p: dict, f: dict, approver: Actor | None, rec: dict) -> dict:
    t = get_store().add_ticket({
        "type": "warranty", "status": "open", "priority": "normal", "order_id": f["order_id"], "customer_id": f["customer_id"],
        "skus": f["skus"], "action_id": rec["action_id"], "case_id": (rec.get("links") or {}).get("case_id"),
        "summary": f"Bảo hành sửa chữa cho đơn {f['order_id']}: {p.get('issue') or 'lỗi sản phẩm'}", "created_at": _ts()})
    return {"ticket_id": t["ticket_id"], "_links": {"ticket_id": t["ticket_id"]}}


register(ActionSpec(
    "warranty.request", "Bảo hành sửa chữa", "Tạo phiếu bảo hành sửa chữa khi sản phẩm còn hạn bảo hành của hãng.",
    frozenset({"bot", "staff"}), _warranty_eval, lambda p, f, a: Approval("auto", None, "Còn hạn bảo hành"), _warranty_execute,
    summary=lambda p, f: f"Bảo hành sửa chữa đơn {f.get('order_id') or p.get('order_id')}",
    policy={"bot": "Yêu cầu khi khách đã xác thực và xác nhận", "staff": "Yêu cầu", "system": "Không", "approval": "Tự động khi còn bảo hành"},
))


# ------------------------------------------------------------------ 7. gửi thông báo cho khách
def _recipient_thread(customer_id: str) -> tuple[str, str]:
    """Kênh gửi: hội thoại Telegram đã liên kết (đẩy tin ngay) > hội thoại web gần nhất > hội thoại tài khoản cus_<mã>."""
    rows = [r for r in get_persistence().conversations.list(limit=2000) if r.get("customer_id") == customer_id]
    tg = next((r for r in rows if r["user_id"].startswith("tg_")), None)
    if tg:
        return tg["user_id"], "telegram"
    if rows:
        return rows[0]["user_id"], rows[0].get("channel") or "web"
    return f"cus_{customer_id}", "web"


def _notify_eval(p: dict, actor: Actor, now: datetime) -> Evaluation:
    from app import guardrails
    cid = p.get("customer_id")
    cust = get_store().get_customer(cid)
    msg = (p.get("message") or "").strip()
    checks = [Check("recipient_exists", bool(cust), "Khách hàng tồn tại" if cust else f"Không tìm thấy khách {cid}")]
    safe = 10 <= len(msg) <= 1000 and guardrails.check_output(msg) is None
    checks.append(Check("content_safe", safe, "Nội dung hợp lệ" if safe else "Nội dung rỗng, quá dài hoặc chứa thông tin hệ thống"))
    if cust:
        mine = {o["order_id"] for o in get_store().orders_of(cid, limit=500)}
        foreign = sorted(set(re.findall(r"\bDH\d{5}\b", msg.upper())) - mine)
        checks.append(Check("no_foreign_data", not foreign, "Chỉ nhắc đơn của chính khách" if not foreign else f"Nhắc đơn không thuộc khách: {', '.join(foreign)}"))
    since = now - timedelta(hours=24)
    sent = [a for a in _repo().list(3000) if a.get("action") == "notification.send" and a.get("status") == "executed"
            and a.get("customer_id") == cid and (a.get("executed_at") or "") >= since.isoformat(timespec="seconds")]
    limit = get_settings().notification_daily_limit
    checks.append(Check("rate_limit", len(sent) < limit, f"Đã gửi {len(sent)}/{limit} thông báo trong 24 giờ"))
    quiet = not (8 <= now.hour < 21)
    checks.append(Check("quiet_hours", not quiet, "Trong giờ 8h-21h" if not quiet else "Ngoài giờ 8h-21h: nên hẹn gửi lại", blocking=False))
    user_id, channel = _recipient_thread(cid) if cust else (None, None)
    return Evaluation(checks, {"customer_id": cid, "user_id": user_id, "channel": channel, "order_id": p.get("order_id")})


def _notify_approval(p: dict, f: dict, actor: Actor) -> Approval:
    if actor.kind == "staff":
        return Approval("auto", None, "Nhân viên gửi")
    if get_settings().proactive_auto_notify and p.get("severity") == "low":
        return Approval("auto", None, "Cấu hình cho phép tự gửi thông báo mức thấp")
    return Approval("required", "agent", "Thông báo chủ động do hệ thống đề xuất: nhân viên duyệt nội dung trước khi gửi")


def _notify_execute(p: dict, f: dict, approver: Actor | None, rec: dict) -> dict:
    from app.notify import deliver
    return deliver(f["customer_id"], p["message"], kind="notification", meta={"action_id": rec["action_id"], "reason": p.get("reason")})


register(ActionSpec(
    "notification.send", "Gửi thông báo cho khách", "Đẩy tin nhắn chủ động tới khách (Telegram nếu đã liên kết, ngược lại vào hội thoại web).",
    frozenset({"staff", "system"}), _notify_eval, _notify_approval, _notify_execute,
    summary=lambda p, f: f"Thông báo tới {f.get('customer_id') or p.get('customer_id')}: {(p.get('message') or '')[:80]}",
    risk=lambda p, f, a: "medium" if a.kind == "system" else "low",
    policy={"bot": "Không (bot chỉ trả lời trong hội thoại đang diễn ra)", "staff": "Gửi", "system": "Chỉ đề xuất",
            "approval": "Nhân viên gửi trực tiếp; đề xuất của hệ thống cần nhân viên duyệt; giới hạn số thông báo mỗi khách / 24 giờ"},
))


# ------------------------------------------------------------------ cổng: yêu cầu / duyệt / từ chối
def find_by_key(key: str) -> dict | None:
    return next((a for a in _repo().list(5000) if a.get("idempotency_key") == key), None)


def request(name: str, params: dict, actor: Actor, *, idempotency_key: str | None = None, links: dict | None = None) -> dict:
    """Yêu cầu một thao tác. Trả về bản ghi (status cho biết kết quả: executed / pending_approval / blocked / denied / failed)."""
    spec = SPECS.get(name)
    if not spec:
        raise ActionError(f"Không có thao tác '{name}'")
    if idempotency_key:
        old = find_by_key(idempotency_key)
        if old and old["status"] not in ("denied", "blocked", "failed", "rejected", "cancelled"):
            return old  # gọi lại cùng yêu cầu (bot lặp tool, người dùng bấm 2 lần): không làm 2 lần
    now = _now()
    rec: dict = {"action": name, "title": spec.title, "params": params, "requested_by": actor.to_dict(),
                 "created_at": now.isoformat(timespec="seconds"), "idempotency_key": idempotency_key, "links": links or {},
                 "user_id": (links or {}).get("user_id")}
    if actor.kind not in spec.requesters:
        note = f"Tác nhân '{actor.kind}' không có quyền yêu cầu '{spec.title}'"
        rec.update(status="denied", checks=[], facts={}, approval=None, risk="low", note=note, summary=spec.title,
                   history=[_event("requested", actor.label), _event("denied", "gateway", note)])
        log.warning("Action Gateway từ chối: %s", note)
        return _repo().add(rec)

    ev = spec.evaluate(params, actor, now)
    failed = [c for c in ev.checks if c.blocking and not c.ok]
    rec.update(checks=[asdict(c) for c in ev.checks], facts=ev.facts, customer_id=ev.facts.get("customer_id"),
               order_id=ev.facts.get("order_id") or params.get("order_id"), summary=spec.summary(params, ev.facts),
               risk=spec.risk(params, ev.facts, actor))
    hist = [_event("requested", actor.label, rec["summary"]),
            _event("checked", "gateway", f"{len(ev.checks) - len(failed)}/{len(ev.checks)} điều kiện đạt")]
    if failed:
        rec.update(status="blocked", approval=None, note="; ".join(c.detail for c in failed),
                   history=hist + [_event("blocked", "gateway", "; ".join(c.name for c in failed))])
        return _repo().add(rec)

    ap = spec.approval(params, ev.facts, actor)
    rec["approval"] = asdict(ap)
    if ap.mode == "auto":
        rec.update(status="executing", history=hist + [_event("auto_approved", "gateway", ap.reason)])
        return _execute(spec, _repo().add(rec), None)

    rec.update(status="pending_approval", history=hist + [_event("approval_required", "gateway", f"{ROLE_VI.get(ap.role, ap.role)}: {ap.reason}")])
    rec = _repo().add(rec)
    if spec.on_pending:
        extra = spec.on_pending(params, ev.facts, rec) or {}
        if extra:
            rec = _repo().update(rec["action_id"], {"links": {**rec.get("links", {}), **extra}}) or rec
    return rec


def _execute(spec: ActionSpec, rec: dict, approver: Actor | None) -> dict:
    by = approver.label if approver else "gateway"
    try:
        result = spec.execute(rec["params"], rec["facts"], approver, rec)
        links = result.pop("_links", None) or {}
        changes = {"status": "executed", "result": result, "executed_at": _ts(), "links": {**(rec.get("links") or {}), **links},
                   "history": [*rec["history"], _event("executed", by, {k: v for k, v in result.items() if k != "refund"})]}
    except Exception as e:  # lỗi khi thực thi: ghi lại, không nuốt im lặng
        if not isinstance(e, ActionError):
            log.exception("Thực thi %s thất bại", rec["action"])
        changes = {"status": "failed", "result": {"error": str(e) or type(e).__name__}, "executed_at": _ts(),
                   "history": [*rec["history"], _event("failed", by, str(e) or type(e).__name__)]}
    return _repo().update(rec["action_id"], changes) or {**rec, **changes}


FOLLOWUP = {  # (thao tác, kết quả) -> tin báo khách trong chính hội thoại đã yêu cầu
    ("refund.create", "executed"): "Dạ yêu cầu hoàn {amount} cho đơn {order_id} (mã {refund}) đã được duyệt. Anh/chị gửi trả sản phẩm kèm hộp, "
                                   "phụ kiện và hoá đơn; tiền về phương thức thanh toán gốc trong 3-7 ngày làm việc sau khi kho nhận hàng ạ.",
    ("refund.create", "rejected"): "Dạ yêu cầu hoàn tiền cho đơn {order_id} chưa được duyệt: {note}. Anh/chị cần hỗ trợ thêm cứ nhắn em ạ.",
    ("exchange.request", "executed"): "Dạ yêu cầu đổi sản phẩm cho đơn {order_id} đã được duyệt (phiếu {ticket}). Nhân viên sẽ liên hệ hẹn đổi ạ.",
    ("exchange.request", "rejected"): "Dạ yêu cầu đổi sản phẩm cho đơn {order_id} chưa được duyệt: {note}.",
    ("order.change_address", "executed"): "Dạ địa chỉ giao đơn {order_id} đã được cập nhật theo yêu cầu của anh/chị ạ.",
    ("order.change_address", "rejected"): "Dạ yêu cầu đổi địa chỉ đơn {order_id} chưa được duyệt: {note}.",
    ("*", "blocked"): "Dạ yêu cầu {title_lower} cho đơn {order_id} chưa thực hiện được vì điều kiện đã thay đổi: {note}.",
}


def _after_decision(rec: dict) -> None:
    """Sau khi nhân viên duyệt / từ chối (hoặc bị chặn lúc duyệt): cập nhật ca xử lý và báo khách ngay trong hội thoại đã yêu cầu."""
    links, status = rec.get("links") or {}, rec.get("status")
    if links.get("case_id"):
        cases = get_persistence().cases
        case = cases.get(links["case_id"])
        if case:
            new = "resolved" if status == "executed" else "closed"
            cases.update(case["case_id"], {"status": new, "outcome": status, "updated_at": _ts(),
                                           **({"resolved_at": _ts()} if new == "resolved" else {}),
                                           "actions": [{**a, "status": status} if a.get("action_id") == rec["action_id"] else a for a in case.get("actions") or []],
                                           "timeline": [*(case.get("timeline") or []), {"at": _ts(), "event": f"approval_{status}", "detail": rec["action_id"]}]})
    user_id = links.get("user_id")
    if not user_id or (rec.get("requested_by") or {}).get("kind") == "staff":
        return
    tpl = FOLLOWUP.get((rec["action"], status)) or (FOLLOWUP[("*", "blocked")] if status == "blocked" else None)
    if not tpl:
        return
    res, facts = rec.get("result") or {}, rec.get("facts") or {}
    text = tpl.format(amount=vnd(facts.get("amount")), order_id=rec.get("order_id"), refund=res.get("refund_request_id") or links.get("refund_request_id"),
                      ticket=res.get("ticket_id"), note=(rec.get("staff_note") or rec.get("note") or "nhân viên sẽ liên hệ giải thích").rstrip("."),
                      title_lower=rec["title"].lower())
    try:
        from app.graph import append_message
        from app.notify import send_telegram_sync
        row = get_persistence().conversations.get(user_id) or {}
        append_message(user_id, {"role": "assistant", "content": text, "kind": "update", "meta": {"action_id": rec["action_id"]}},
                       row.get("channel") or ("telegram" if user_id.startswith("tg_") else "web"))
        if user_id.startswith("tg_"):
            send_telegram_sync(user_id, text)
    except Exception:
        log.exception("Không gửi được tin báo kết quả duyệt %s", rec["action_id"])


def _staff_can_decide(rec: dict, staff: dict) -> Actor:
    approver = Actor.staff(staff)
    need = (rec.get("approval") or {}).get("role") or "agent"
    if ROLE_RANK.get(approver.role or "", 0) < ROLE_RANK.get(need, 1):
        raise PermissionDenied(f"Thao tác này cần {ROLE_VI.get(need, need)} duyệt")
    req = rec.get("requested_by") or {}
    if req.get("kind") == "staff" and req.get("id") == approver.id:
        raise PermissionDenied("Không được tự duyệt yêu cầu do chính mình tạo")
    return approver


def approve(action_id: str, staff: dict, note: str | None = None) -> dict:
    """Nhân viên duyệt: kiểm tra quyền, kiểm tra lại điều kiện rồi thực thi. Hai người bấm cùng lúc thì một người nhận Conflict."""
    rec = _repo().get(action_id)
    if not rec:
        raise NotFound("Không tìm thấy yêu cầu thao tác")
    if rec["status"] != "pending_approval":
        raise Conflict("Yêu cầu này không ở trạng thái chờ duyệt")
    spec = SPECS[rec["action"]]
    approver = _staff_can_decide(rec, staff)
    ev = spec.evaluate({**rec["params"], "_self": action_id}, Actor(**rec["requested_by"]), _now())
    failed = [c for c in ev.checks if c.blocking and not c.ok]
    hist = [*rec["history"], _event("approve_clicked", approver.label, note),
            _event("rechecked", "gateway", f"{len(ev.checks) - len(failed)}/{len(ev.checks)} điều kiện đạt")]
    if failed:
        why = "; ".join(c.detail for c in failed)
        changes = {"status": "blocked", "checks": [asdict(c) for c in ev.checks], "note": f"Điều kiện thay đổi khi duyệt: {why}",
                   "decided_by": approver.id, "decided_at": _ts(), "history": hist + [_event("blocked", "gateway", why)]}
        updated = _repo().update(action_id, changes, expect_status="pending_approval")
        if not updated:
            raise Conflict("Yêu cầu vừa được người khác xử lý")
        if spec.on_reject:
            spec.on_reject(updated, staff, f"Điều kiện không còn đạt: {why}")
        _after_decision(updated)
        return updated
    claimed = _repo().update(action_id, {"status": "executing", "facts": ev.facts, "checks": [asdict(c) for c in ev.checks],
                                         "decided_by": approver.id, "decided_at": _ts(), "staff_note": note,
                                         "history": hist + [_event("approved", approver.label, note)]},
                             expect_status="pending_approval")
    if not claimed:
        raise Conflict("Yêu cầu vừa được người khác xử lý")
    done = _execute(spec, claimed, approver)
    _after_decision(done)
    return done


def reject(action_id: str, staff: dict, note: str | None = None) -> dict:
    rec = _repo().get(action_id)
    if not rec:
        raise NotFound("Không tìm thấy yêu cầu thao tác")
    if rec["status"] != "pending_approval":
        raise Conflict("Yêu cầu này không ở trạng thái chờ duyệt")
    approver = _staff_can_decide(rec, staff)
    updated = _repo().update(action_id, {"status": "rejected", "decided_by": approver.id, "decided_at": _ts(), "staff_note": note,
                                         "history": [*rec["history"], _event("rejected", approver.label, note)]},
                             expect_status="pending_approval")
    if not updated:
        raise Conflict("Yêu cầu vừa được người khác xử lý")
    spec = SPECS[rec["action"]]
    if spec.on_reject:
        spec.on_reject(updated, staff, note or "Nhân viên từ chối")
    _after_decision(updated)
    return updated


def cancel(action_id: str, reason: str, by: str = "system") -> dict | None:
    """Huỷ yêu cầu đang chờ duyệt (ví dụ cảnh báo chủ động đã tự hết: đơn đã giao xong)."""
    rec = _repo().get(action_id)
    if not rec or rec["status"] != "pending_approval":
        return None
    updated = _repo().update(action_id, {"status": "cancelled", "note": reason,
                                         "history": [*rec["history"], _event("cancelled", by, reason)]}, expect_status="pending_approval")
    if updated and SPECS[rec["action"]].on_reject:
        SPECS[rec["action"]].on_reject(updated, {"username": by}, reason)
    return updated


# ------------------------------------------------------------------ truy vấn
def list_actions(status: str | None = None, customer_id: str | None = None, limit: int = 300) -> list[dict]:
    rows = _repo().list(5000)
    if status:
        wanted = set(status.split(","))
        rows = [r for r in rows if r.get("status") in wanted]
    if customer_id:
        rows = [r for r in rows if r.get("customer_id") == customer_id]
    return rows[:limit]


def get_action(action_id: str) -> dict | None:
    return _repo().get(action_id)


def pending_count() -> int:
    return _repo().count_by_status().get("pending_approval", 0)


def permission_matrix() -> dict:
    return {
        "thresholds": {"auto_refund_max_vnd": REVIEW_THRESHOLD_VND, "admin_approval_above_vnd": _admin_threshold(),
                       "notification_daily_limit": get_settings().notification_daily_limit},
        "actions": [{"action": s.name, "title": s.title, "description": s.description, "requesters": sorted(s.requesters), **s.policy}
                    for s in SPECS.values()],
        "rules": [
            "Mọi điều kiện được kiểm tra bằng code ngay trước khi thực thi và kiểm tra lại khi duyệt.",
            "Không ai được tự duyệt yêu cầu do chính mình tạo.",
            "Bot chỉ thao tác trên đơn của khách đã xác thực và sau khi khách xác nhận rõ ràng.",
            "Hai người duyệt cùng lúc: chỉ một người thành công, người còn lại nhận lỗi xung đột.",
        ],
    }
