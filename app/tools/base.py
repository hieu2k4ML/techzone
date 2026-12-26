from __future__ import annotations

import contextvars
import json
import logging
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from app.config import get_settings
from app.data_store import get_store, normalize_phone

log = logging.getLogger(__name__)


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


# Chỉ runner đánh giá đặt (evals/e2e): giả lập tool lỗi để đo cách hệ thống xử lý. {tên tool: "error" | "timeout"}.
# ContextVar nên chỉ ảnh hưởng đúng lượt chat của case đánh giá, không lan sang request khác.
tool_faults: contextvars.ContextVar[dict[str, str] | None] = contextvars.ContextVar("tool_faults", default=None)


class ToolTimeout(Exception):
    pass


def execute(by_name: dict[str, Tool], ctx: ToolContext, name: str, args: dict, *, fill_missing: bool = False) -> tuple[str, bool]:
    """Chạy một tool model yêu cầu (dùng chung cho vòng lặp Gemini và Claude) -> (output, is_error).
    Mỗi lần chạy là một observation "tool.<tên>" trong trace (input, output, lỗi, thời gian)."""
    from app.observability import tracing

    tool = by_name.get(name)
    with tracing.observe(f"tool.{name}", as_type="tool", input=args) as obs:
        try:
            if tool is None:
                raise ToolError(f"Tool {name} không tồn tại.")
            fault = (tool_faults.get() or {}).get(name)
            if fault == "timeout":
                raise ToolTimeout(f"{name} quá thời gian chờ")
            if fault:
                raise RuntimeError(f"lỗi giả lập ({fault})")
            # Gemini có thể bỏ qua tham số nullable: tool của ta yêu cầu đủ mọi tham số nên điền None
            full_args = {k: args.get(k) for k in tool.properties} if fill_missing else dict(args)
            output, is_error = tool.run(ctx, full_args), False
        except ToolError as e:
            output, is_error = str(e), True
        except Exception as e:  # lỗi hệ thống: không để lộ chi tiết cho khách
            log.exception("Tool %s failed", name)
            output, is_error = f"Lỗi hệ thống khi chạy {name}: {type(e).__name__}", True
        obs.update(output=output, level="ERROR" if is_error else None, status_message=output[:300] if is_error else None)
    return output, is_error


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
