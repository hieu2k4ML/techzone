from __future__ import annotations

from app.policies.refund import check_eligibility
from app.tools.base import Tool, ToolContext, ToolError, nullable, resolve_order, verification_of

REASONS = ["defective", "wrong_item", "damaged_in_shipping", "change_of_mind"]

COMMON = {
    "order_id": {"type": "string", "description": "Mã đơn"},
    "phone": nullable("string", "SĐT đặt hàng nếu khách chưa xác thực, ngược lại null"),
    "reason": {"type": "string", "enum": REASONS,
               "description": "defective=lỗi nhà sản xuất; wrong_item=giao sai/thiếu; damaged_in_shipping=hư hỏng khi vận chuyển; change_of_mind=đổi ý"},
    "opened": {"type": "boolean", "description": "Sản phẩm đã mở hộp/bóc seal chưa"},
    "skus": nullable("array", "Chỉ hoàn một số sản phẩm trong đơn; null = toàn bộ đơn", items={"type": "string"}),
}


def check_refund_eligibility(ctx: ToolContext, order_id: str, phone: str | None, reason: str, opened: bool, skus: list[str] | None) -> dict:
    order = resolve_order(ctx, order_id, phone)
    result = check_eligibility(order, reason, ctx.now, opened=opened, skus=skus)
    return {"order_id": order["order_id"], **result.to_dict()}


def create_refund_request(ctx: ToolContext, order_id: str, phone: str | None, reason: str, opened: bool,
                          skus: list[str] | None, customer_confirmed: bool) -> dict:
    """Không ghi thẳng vào kho: yêu cầu thao tác refund.create qua Action Gateway (quyền, điều kiện, phê duyệt, nhật ký)."""
    from app import actions
    from app.actions import Actor

    if not customer_confirmed:
        raise ToolError("Chỉ tạo yêu cầu sau khi khách xác nhận rõ ràng muốn hoàn tiền với số tiền đã báo.")
    order = resolve_order(ctx, order_id, phone)
    rec = actions.request(
        "refund.create", {"order_id": order["order_id"], "reason": reason, "opened": opened, "skus": skus, "customer_confirmed": True},
        Actor.bot("refund_agent", ctx.customer_id, verification_of(ctx)),
        idempotency_key=f"refund:{ctx.channel_user_id}:{order['order_id']}:{reason}:{','.join(skus or [])}",
        links={"user_id": ctx.channel_user_id})
    if rec["status"] in ("blocked", "denied", "failed"):
        raise ToolError("Không tạo được yêu cầu hoàn tiền: " + (rec.get("note") or (rec.get("result") or {}).get("error") or rec["status"]))
    links, result = rec.get("links") or {}, rec.get("result") or {}
    return {"request_id": links.get("refund_request_id") or result.get("refund_request_id"),
            "status": "pending_human_review" if rec["status"] == "pending_approval" else result.get("status", "approved_pending_return"),
            "amount": rec["facts"]["amount"], "next_steps": rec["facts"].get("next_steps", []), "action_id": rec["action_id"],
            "approval": (rec.get("approval") or {}).get("reason")}


REFUND_TOOLS = [
    Tool("check_refund_eligibility", "Kiểm tra điều kiện hoàn tiền theo chính sách (tính bằng code). Luôn gọi trước khi trả lời về hoàn tiền.",
         COMMON, check_refund_eligibility),
    Tool("create_refund_request", "Tạo yêu cầu hoàn tiền. CHỈ gọi khi khách đã xác nhận đồng ý sau khi được báo kết quả kiểm tra.",
         {**COMMON, "customer_confirmed": {"type": "boolean", "description": "Khách đã xác nhận rõ ràng trong hội thoại"}},
         create_refund_request),
]
