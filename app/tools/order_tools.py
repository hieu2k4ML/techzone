from __future__ import annotations

from app.data_store import get_store
from app.tools.base import Tool, ToolContext, ToolError, mask_address, nullable, resolve_order

STATUS_VI = {
    "pending": "Chờ xác nhận", "confirmed": "Đã xác nhận, đang chuẩn bị hàng", "shipping": "Đang giao",
    "delivered": "Đã giao", "cancelled": "Đã huỷ",
}

PHONE = nullable("string", "Số điện thoại đặt hàng do khách cung cấp; chỉ cần khi khách chưa xác thực, ngược lại để null.")


def _summary(o: dict) -> dict:
    return {
        "order_id": o["order_id"], "status": o["status"], "status_vi": STATUS_VI[o["status"]],
        "created_at": o["created_at"], "items": [{"name": i["name"], "sku": i["sku"], "qty": i["qty"], "unit_price": i["unit_price"]} for i in o["items"]],
        "total": o["total"], "shipping_fee": o["shipping_fee"], "payment_method": o["payment_method"],
        "carrier": o["carrier"], "tracking_no": o["tracking_no"], "estimated_delivery": o["estimated_delivery"],
        "delivered_at": o["delivered_at"], "refund_status": o["refund_status"],
        "shipping_address": mask_address(o["shipping_address"]),
    }


def get_order(ctx: ToolContext, order_id: str, phone: str | None) -> dict:
    return _summary(resolve_order(ctx, order_id, phone))


def list_my_orders(ctx: ToolContext, phone: str | None) -> dict:
    store = get_store()
    if not ctx.customer_id:
        cust = store.customer_by_phone(phone) if phone else None
        if not cust:
            raise ToolError("NEED_VERIFICATION: cần số điện thoại đặt hàng hợp lệ để liệt kê đơn.")
        ctx.customer_id = cust["customer_id"]
    orders = store.orders_of(ctx.customer_id, limit=10)
    return {"orders": [{"order_id": o["order_id"], "status_vi": STATUS_VI[o["status"]], "created_at": o["created_at"][:10],
                        "total": o["total"], "first_item": o["items"][0]["name"]} for o in orders],
            "note": None if orders else "Khách chưa có đơn hàng nào."}


def track_shipment(ctx: ToolContext, order_id: str, phone: str | None) -> dict:
    o = resolve_order(ctx, order_id, phone)
    if not o["tracking_no"]:
        return {"order_id": o["order_id"], "status_vi": STATUS_VI[o["status"]], "message": "Đơn chưa được bàn giao cho đơn vị vận chuyển."}
    return {"order_id": o["order_id"], "carrier": o["carrier"], "tracking_no": o["tracking_no"],
            "status_vi": STATUS_VI[o["status"]], "estimated_delivery": o["estimated_delivery"], "events": o["tracking_events"]}


ORDER_TOOLS = [
    Tool("get_order", "Tra cứu chi tiết một đơn hàng theo mã đơn (DHxxxxx): trạng thái, sản phẩm, tổng tiền, vận chuyển.",
         {"order_id": {"type": "string", "description": "Mã đơn, ví dụ DH10023"}, "phone": PHONE}, get_order),
    Tool("list_my_orders", "Liệt kê tối đa 10 đơn gần nhất của khách (dùng khi khách không nhớ mã đơn).",
         {"phone": PHONE}, list_my_orders),
    Tool("track_shipment", "Xem hành trình vận chuyển chi tiết của đơn hàng.",
         {"order_id": {"type": "string", "description": "Mã đơn"}, "phone": PHONE}, track_shipment),
]
