"""Counterfactual Analysis: mô phỏng và so sánh các phương án giải quyết một yêu cầu.

Với cùng một đơn hàng và tình huống (lỗi nhà sản xuất, giao sai, đổi ý, huỷ đơn...), liệt kê MỌI phương án mà chính sách cho phép
(hoàn tiền, đổi mới, bảo hành sửa chữa, khắc phục theo lỗi đã biết, huỷ đơn, từ chối nhận hàng...) và mô phỏng kết quả của từng
phương án nếu chọn nó: khách nhận gì, mất gì, mất bao lâu, có hợp chính sách không, cần ai duyệt, rủi ro.
Phương án được chấm điểm bằng công thức minh bạch (hằng số ở dưới) rồi xếp hạng; phương án không hợp chính sách vẫn được liệt kê
(để nhân viên thấy vì sao bị loại) nhưng không bao giờ được đề xuất.

Toàn bộ tính bằng code từ dữ liệu đơn + app/policies/refund.py + thời hạn bảo hành sản phẩm: không cần LLM, chạy được khi hết quota.
"""
from __future__ import annotations

from datetime import datetime

from app.config import get_settings
from app.data_store import get_store
from app.policies.refund import DEFECT_WINDOW_DAYS, REVIEW_THRESHOLD_VND, SHORT_WINDOW_DAYS, check_eligibility

# Thời gian xử lý (ngày) theo tài liệu chính sách: hoàn tiền 3-7 ngày làm việc sau khi kho nhận hàng; gửi trả 1-3 ngày;
# bảo hành sửa chữa 7-15 ngày làm việc; đơn bị từ chối nhận quay về kho 2-4 ngày.
DAYS = {
    "refund": (4, 10), "exchange": (3, 7), "warranty_repair": (7, 15), "troubleshoot": (0, 1), "cancel": (3, 7),
    "cancel_cod": (0, 0), "refuse_delivery": (5, 11), "receive_then_return": (5, 12), "keep": (0, 0),
}
# Mức hài lòng ước tính (0-100) trước khi trừ điểm: phản ánh kết quả khách nhận được
BASE_SATISFACTION = {
    "refund": 80, "exchange": 85, "warranty_repair": 60, "troubleshoot": 55, "cancel": 85, "refuse_delivery": 65,
    "receive_then_return": 50, "keep": 40,
}
PREFERENCE_BONUS = 10        # trùng phương án khách mong muốn
TIME_PENALTY_PER_DAY = 1.5   # mỗi ngày chờ tối đa
LOSS_PENALTY = 40            # nhân với tỉ lệ tiền khách mất / giá trị sản phẩm
APPROVAL_PENALTY = {"agent": 5, "admin": 8}
RISK_PENALTY = {"low": 0, "medium": 3, "high": 6}
PREF_OF = {"refund": "refund", "exchange": "exchange", "warranty_repair": "repair", "cancel": "refund", "refuse_delivery": "refund"}


def _vnd(n: int) -> str:
    return f"{int(n):,}".replace(",", ".") + "đ"


def _approval_role(amount: int, needs_review: bool) -> str | None:
    if not needs_review:
        return None
    return "admin" if amount > get_settings().approval_admin_threshold_vnd else "agent"


def _opt(key: str, title: str, *, feasible: bool, policy: str, customer_gets: str, refund_amount: int | None = None,
         customer_loss: int = 0, value: int = 0, approval: str | None = None, risk: str = "low", action: str | None = None,
         action_params: dict | None = None, notes: list[str] | None = None, days_key: str | None = None) -> dict:
    d = DAYS[days_key or key]
    return {"key": key, "title": title, "feasible": feasible, "policy": policy, "customer_gets": customer_gets,
            "refund_amount": refund_amount, "customer_loss": customer_loss, "value": value, "days": list(d), "approval": approval,
            "risk": risk, "action": action, "action_params": action_params or {}, "notes": notes or []}


def _score(o: dict, preference: str | None) -> dict:
    base = BASE_SATISFACTION.get(o["key"], 50)
    parts = {"base": base}
    if preference and PREF_OF.get(o["key"]) == preference:
        parts["preference"] = PREFERENCE_BONUS
    parts["time"] = -TIME_PENALTY_PER_DAY * o["days"][1]
    if o["value"]:
        parts["loss"] = -LOSS_PENALTY * min(1.0, o["customer_loss"] / o["value"])
    if o["approval"]:
        parts["approval"] = -APPROVAL_PENALTY[o["approval"]]
    parts["risk"] = -RISK_PENALTY[o["risk"]]
    score = max(0.0, min(100.0, sum(parts.values())))
    return {**o, "score": round(score, 1), "score_parts": {k: round(v, 1) for k, v in parts.items()}}


def simulate(order: dict, *, situation: str, opened: bool | None = None, now: datetime | None = None,
             skus: list[str] | None = None, preference: str | None = None) -> dict:
    """situation: defective | wrong_item | damaged_in_shipping | change_of_mind | cancel_order.
    Trả về {"options": [...] đã xếp hạng, "recommended": key | None, "facts": {...}, "assumptions": [...]}."""
    now = now or get_settings().now()
    store = get_store()
    items = [it for it in order["items"] if not skus or it["sku"] in skus] or order["items"]
    value = sum(it["qty"] * it["unit_price"] for it in items)
    status = order["status"]
    prepaid = (order.get("payment_method") or "").strip().lower() not in ("", "cod")
    days_since = None
    if order.get("delivered_at"):
        days_since = (now - datetime.fromisoformat(order["delivered_at"]).replace(tzinfo=None)).days
    sku_list = [it["sku"] for it in items]
    opts: list[dict] = []

    if status in ("pending", "confirmed"):
        amount = order["total"] if prepaid else 0
        opts.append(_opt("cancel", "Huỷ đơn" + (f" và hoàn {_vnd(amount)}" if prepaid else ""), feasible=True, policy="eligible",
                         customer_gets=f"Hoàn {_vnd(amount)} về phương thức thanh toán" if prepaid else "Huỷ đơn, không phát sinh thanh toán (COD)",
                         refund_amount=amount, value=order["total"], approval=_approval_role(amount, amount > REVIEW_THRESHOLD_VND),
                         action="order.cancel", action_params={"order_id": order["order_id"]},
                         days_key="cancel" if prepaid else "cancel_cod",
                         notes=["Đơn chưa bàn giao vận chuyển: huỷ miễn phí."]))
        opts.append(_opt("keep", "Giữ đơn, tiếp tục giao", feasible=True, policy="n/a", customer_gets="Nhận hàng như dự kiến",
                         value=order["total"]))
    elif status == "shipping":
        opts.append(_opt("refuse_delivery", "Từ chối nhận hàng khi shipper giao", feasible=True, policy="eligible",
                         customer_gets=(f"Hoàn {_vnd(order['total'])} sau khi hàng về kho" if prepaid else "Không phải thanh toán (COD)"),
                         refund_amount=order["total"] if prepaid else 0, value=order["total"],
                         notes=["Đơn đang giao không huỷ được trên hệ thống; từ chối nhận thì đơn được huỷ khi hàng về kho."]))
        opts.append(_opt("receive_then_return", "Nhận hàng rồi đổi ý trong 7 ngày", feasible=True, policy="eligible",
                         customer_gets="Hoàn 100% nếu còn seal (trừ phí giao), 85% nếu đã mở hộp",
                         refund_amount=value, customer_loss=order.get("shipping_fee") or 0, value=value,
                         notes=["Theo chính sách đổi ý: không hoàn phí giao hàng."]))
        opts.append(_opt("keep", "Giữ đơn", feasible=True, policy="n/a", customer_gets="Nhận hàng như dự kiến", value=value))
    elif status == "delivered":
        reason = situation if situation in ("defective", "wrong_item", "damaged_in_shipping", "change_of_mind") else "defective"
        res = check_eligibility(order, reason, now, opened=bool(opened), skus=skus)
        feasible = res.decision != "not_eligible"
        opts.append(_opt("refund", f"Hoàn tiền {_vnd(res.refund_amount)}" if feasible else "Hoàn tiền", feasible=feasible,
                         policy=res.decision, customer_gets=f"Hoàn {_vnd(res.refund_amount)}" if feasible else "Không đủ điều kiện",
                         refund_amount=res.refund_amount, customer_loss=max(0, value - res.refund_amount) if feasible else value, value=value,
                         approval=_approval_role(res.refund_amount, res.decision == "needs_review"),
                         risk="high" if res.refund_amount > get_settings().approval_admin_threshold_vnd else "medium" if res.decision == "needs_review" else "low",
                         action="refund.create",
                         action_params={"order_id": order["order_id"], "reason": reason, "opened": bool(opened), "skus": skus},
                         notes=res.reasons))
        if reason in ("defective", "wrong_item", "damaged_in_shipping"):
            window = DEFECT_WINDOW_DAYS if reason == "defective" else SHORT_WINDOW_DAYS
            ok = days_since is not None and days_since <= window
            opts.append(_opt("exchange", "Đổi sản phẩm mới cùng mẫu" if reason == "defective" else "Giao lại đúng sản phẩm",
                             feasible=ok, policy=("eligible" if reason == "defective" else "needs_review") if ok else "not_eligible",
                             customer_gets="Sản phẩm mới" if ok else f"Quá {window} ngày đổi", value=value,
                             approval=None if reason == "defective" else "agent", risk="low" if reason == "defective" else "medium",
                             action="exchange.request", action_params={"order_id": order["order_id"], "reason": reason, "skus": skus},
                             notes=[f"Đổi trong {window} ngày kể từ ngày giao (đã giao {days_since} ngày)."]))
        if reason == "defective":
            months = min((store.products.get(s, {}).get("warranty_months") or 0) for s in sku_list) if sku_list else 0
            ok = days_since is not None and months > 0 and days_since <= months * 30
            opts.append(_opt("warranty_repair", "Bảo hành sửa chữa miễn phí", feasible=ok, policy="eligible" if ok else "not_eligible",
                             customer_gets="Sửa / thay linh kiện miễn phí, giữ máy" if ok else "Hết hoặc không có bảo hành",
                             value=value, action="warranty.request", action_params={"order_id": order["order_id"], "skus": skus},
                             notes=[f"Bảo hành {months} tháng; sửa chữa 7-15 ngày làm việc, laptop/điện thoại trên 15 ngày được mượn máy."]))
            issues = [i for i in store.known_issues if i["sku"] in sku_list]
            if issues:
                opts.append(_opt("troubleshoot", "Khắc phục theo lỗi đã biết của hãng", feasible=True, policy="n/a",
                                 customer_gets="Khắc phục ngay, không phải gửi máy", value=value,
                                 notes=[i["issue"] for i in issues[:2]]))
        if reason == "change_of_mind":
            opts.append(_opt("keep", "Giữ sản phẩm", feasible=True, policy="n/a", customer_gets="Không mất phí", value=value))
    else:
        opts.append(_opt("keep", "Không có phương án xử lý", feasible=False, policy="not_eligible",
                         customer_gets=f"Đơn ở trạng thái '{status}'", value=value))

    scored = sorted((_score(o, preference) for o in opts), key=lambda o: (not o["feasible"], -o["score"]))
    actionable = [o for o in scored if o["feasible"] and o["action"]]
    return {
        "order_id": order["order_id"], "situation": situation, "preference": preference,
        "facts": {"status": status, "days_since_delivery": days_since, "value": value, "prepaid": prepaid,
                  "payment_method": order.get("payment_method"), "skus": sku_list},
        "options": scored,
        "recommended": actionable[0]["key"] if actionable else None,
        "assumptions": [
            "Điểm = mức hài lòng cơ sở + ưu tiên của khách - thời gian chờ - tiền khách mất - chờ duyệt - rủi ro (hằng số trong counterfactual.py).",
            "Thời gian theo tài liệu chính sách: hoàn tiền 3-7 ngày làm việc sau khi kho nhận hàng, bảo hành 7-15 ngày làm việc.",
            "Phương án không hợp chính sách vẫn được liệt kê để giải thích, nhưng không bao giờ được đề xuất.",
        ],
    }
