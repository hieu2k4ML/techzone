"""Chính sách hoàn tiền của TechZone, viết bằng code để LLM KHÔNG tự quyết định.

Tóm tắt (bản đầy đủ: docs/refund_policy.md):
- Đơn chưa giao cho vận chuyển (pending/confirmed): huỷ đơn, hoàn 100%.
- Đơn đang giao (shipping): chưa hoàn được; khách có thể từ chối nhận hàng.
- Đơn đã huỷ / đã hoàn tiền trước đó: không hoàn nữa.
- Đã giao:
    * Lỗi nhà sản xuất (defective): trong 30 ngày kể từ ngày giao, hoàn 100%.
    * Giao sai/thiếu/hư hỏng do vận chuyển (wrong_item/damaged_in_shipping): trong 7 ngày, hoàn 100%,
      bắt buộc nhân viên kiểm tra ảnh/video, nên kết quả là needs_review.
    * Đổi ý (change_of_mind): trong 7 ngày.
        - Còn nguyên seal: hoàn 100% giá sản phẩm, trừ phí vận chuyển.
        - Đã mở hộp: hoàn 85% (phí 15%).
- Danh mục không hoàn nếu không phải lỗi: phần mềm bản quyền số, thẻ quà tặng.
  Phụ kiện tai nghe in-ear đã mở hộp không hoàn khi đổi ý (lý do vệ sinh).
- Số tiền hoàn > 5.000.000đ: bắt buộc nhân viên duyệt (needs_review).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Literal

Reason = Literal["defective", "wrong_item", "damaged_in_shipping", "change_of_mind"]
Decision = Literal["eligible", "not_eligible", "needs_review"]

DEFECT_WINDOW_DAYS = 30
SHORT_WINDOW_DAYS = 7
OPENED_RESTOCKING_RATE = 0.15
REVIEW_THRESHOLD_VND = 5_000_000
NON_REFUNDABLE_CATEGORIES = {"software", "gift_card"}
HYGIENE_SKUS = {"AU-APP-PRO2"}  # tai nghe in-ear


@dataclass
class RefundResult:
    decision: Decision
    refund_amount: int
    reasons: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)
    requires_human_approval: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def check_eligibility(order: dict, reason: Reason, now: datetime, opened: bool = False,
                      skus: list[str] | None = None) -> RefundResult:
    status = order["status"]
    items = [it for it in order["items"] if not skus or it["sku"] in skus]
    if not items:
        return RefundResult("not_eligible", 0, ["Không tìm thấy sản phẩm cần hoàn trong đơn hàng."])

    if order.get("refund_status") == "refunded":
        return RefundResult("not_eligible", 0, ["Đơn hàng này đã được hoàn tiền trước đó."])
    if status == "cancelled":
        return RefundResult("not_eligible", 0, ["Đơn hàng đã bị huỷ, không có khoản thanh toán cần hoàn (nếu đã trả trước, tiền tự hoàn trong 3-7 ngày làm việc)."])
    if status in ("pending", "confirmed"):
        amount = order["total"]
        return _finalize(RefundResult("eligible", amount, ["Đơn chưa bàn giao cho đơn vị vận chuyển nên có thể huỷ và hoàn 100%."],
                                      ["Xác nhận huỷ đơn", "Tiền hoàn về phương thức thanh toán gốc trong 3-7 ngày làm việc (COD: không phát sinh thanh toán)."]))
    if status == "shipping":
        return RefundResult("not_eligible", 0, ["Đơn đang trên đường giao nên chưa thể hoàn tiền."],
                            ["Khách có thể từ chối nhận hàng khi shipper giao; sau khi hàng về kho, đơn được huỷ và hoàn tiền nếu đã thanh toán trước."])

    # status == delivered
    delivered_at = datetime.fromisoformat(order["delivered_at"])
    days = (now - delivered_at).days
    item_value = sum(it["qty"] * it["unit_price"] for it in items)
    categories = {it["category"] for it in items}
    reasons: list[str] = [f"Đơn đã giao {days} ngày trước."]

    if reason == "defective":
        if days > DEFECT_WINDOW_DAYS:
            return RefundResult("not_eligible", 0, reasons + [f"Quá {DEFECT_WINDOW_DAYS} ngày đổi trả do lỗi."],
                                ["Sản phẩm vẫn được bảo hành sửa chữa theo thời hạn bảo hành của hãng."])
        return _finalize(RefundResult("eligible", item_value, reasons + ["Lỗi nhà sản xuất trong 30 ngày: hoàn 100% giá sản phẩm."],
                                      ["Mang sản phẩm kèm đầy đủ phụ kiện đến cửa hàng hoặc gửi về kho để kỹ thuật xác nhận lỗi."]))

    if reason in ("wrong_item", "damaged_in_shipping"):
        if days > SHORT_WINDOW_DAYS:
            return RefundResult("not_eligible", 0, reasons + [f"Khiếu nại giao sai/hư hỏng phải gửi trong {SHORT_WINDOW_DAYS} ngày."])
        r = RefundResult("needs_review", item_value + order["shipping_fee"], reasons + ["Cần nhân viên kiểm tra ảnh/video mở hộp."],
                         ["Chuẩn bị ảnh/video tình trạng sản phẩm và tem vận chuyển để gửi nhân viên khi được liên hệ."], requires_human_approval=True)
        return r

    # change_of_mind
    if days > SHORT_WINDOW_DAYS:
        return RefundResult("not_eligible", 0, reasons + [f"Đổi ý chỉ áp dụng trong {SHORT_WINDOW_DAYS} ngày kể từ ngày giao."])
    if categories & NON_REFUNDABLE_CATEGORIES:
        return RefundResult("not_eligible", 0, reasons + ["Phần mềm bản quyền số và thẻ quà tặng không áp dụng hoàn tiền khi đổi ý."])
    if opened and any(it["sku"] in HYGIENE_SKUS for it in items):
        return RefundResult("not_eligible", 0, reasons + ["Tai nghe in-ear đã mở hộp không áp dụng hoàn tiền khi đổi ý (lý do vệ sinh)."])
    if opened:
        amount = round(item_value * (1 - OPENED_RESTOCKING_RATE))
        reasons.append(f"Sản phẩm đã mở hộp: hoàn {int((1 - OPENED_RESTOCKING_RATE) * 100)}% giá sản phẩm.")
    else:
        amount = item_value
        reasons.append("Sản phẩm còn nguyên seal: hoàn 100% giá sản phẩm (không hoàn phí vận chuyển).")
    return _finalize(RefundResult("eligible", amount, reasons,
                                  ["Gửi trả sản phẩm kèm hoá đơn, đầy đủ hộp và phụ kiện.", "Tiền hoàn trong 3-7 ngày làm việc sau khi kho nhận hàng."]))


def _finalize(r: RefundResult) -> RefundResult:
    if r.decision == "eligible" and r.refund_amount > REVIEW_THRESHOLD_VND:
        r.decision = "needs_review"
        r.requires_human_approval = True
        r.reasons.append(f"Số tiền hoàn trên {REVIEW_THRESHOLD_VND:,}đ cần nhân viên duyệt.".replace(",", "."))
    return r
