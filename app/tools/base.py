from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from app.config import get_settings
from app.data_store import get_store, normalize_phone


@dataclass
class ToolContext:
    """Thông tin phiên, truyền vào mọi tool. Quyền truy cập được kiểm tra ở đây, không dựa vào prompt."""
    customer_id: str | None = None
    channel_user_id: str | None = None
    session_id: str | None = None
    now: datetime = field(default_factory=lambda: get_settings().now())
    verification: str | None = None   # account | telegram | phone (xem SupportState.verification)


class ToolError(Exception):
    """Lỗi nghiệp vụ trả về cho model dưới dạng tool_result is_error=True."""


@dataclass
class Tool:
    name: str
    description: str
    properties: dict[str, Any]
    handler: Callable[..., Any]

    def spec(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": self.properties,
                "required": list(self.properties),
                "additionalProperties": False,
            },
        }

    def run(self, ctx: ToolContext, args: dict) -> str:
        result = self.handler(ctx, **args)
        return json.dumps(result, ensure_ascii=False, default=str)


def nullable(type_: str, description: str, **extra: Any) -> dict:
    return {"type": [type_, "null"], "description": description, **extra}


def strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn").lower()


def resolve_order(ctx: ToolContext, order_id: str, phone: str | None) -> dict:
    """Lấy đơn và kiểm tra quyền sở hữu. Nếu khách chưa định danh, xác minh bằng số điện thoại đặt hàng."""
    store = get_store()
    order = store.get_order(order_id)
    if not order:
        raise ToolError(f"Không tìm thấy đơn hàng {order_id}. Hãy nhờ khách kiểm tra lại mã đơn (dạng DHxxxxx).")
    owner = store.get_customer(order["customer_id"])
    if not owner:
        raise ToolError("Không tìm thấy chủ đơn hàng. Chuyển nhân viên kiểm tra.")
    if ctx.customer_id:
        if ctx.customer_id != owner["customer_id"]:
            raise ToolError("Đơn hàng này không thuộc tài khoản của khách đang chat. Không được tiết lộ bất kỳ thông tin nào về đơn.")
    else:
        if not phone:
            raise ToolError("NEED_VERIFICATION: khách chưa xác thực. Hãy hỏi số điện thoại đã dùng để đặt đơn hàng này.")
        if normalize_phone(phone) != owner["phone"]:
            raise ToolError("Số điện thoại không khớp với đơn hàng. Không tiết lộ thông tin đơn; mời khách kiểm tra lại.")
        ctx.customer_id = owner["customer_id"]  # xác thực thành công cho cả phiên
        ctx.verification = "phone"
    return order


def verification_of(ctx: ToolContext) -> str | None:
    """Mức xác thực của phiên: đăng nhập tài khoản (cus_*) mạnh nhất; còn lại theo state (telegram/phone)."""
    if not ctx.customer_id:
        return None
    if (ctx.channel_user_id or "").startswith("cus_"):
        return "account"
    return ctx.verification or "phone"


def mask_address(addr: str) -> str:
    parts = addr.split(",")
    return "***" + ("," + ",".join(parts[1:]) if len(parts) > 1 else "")
