from __future__ import annotations

import operator
from datetime import datetime, timezone
from typing import Annotated, Any, TypedDict


def now_iso() -> str:
    """Thời điểm thật (UTC) gắn vào tin nhắn; không dùng TODAY_OVERRIDE vì đó là ngày giả lập cho dữ liệu nghiệp vụ."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SupportState(TypedDict, total=False):
    # --- Lưu qua các lượt (checkpointer theo thread_id = web_xxx hoặc tg_<chat_id>) ---
    # [{"role": "user"|"assistant"|"staff", "content": str, "ts": iso, "turn_id"?: str, "staff_name"?: str}]
    messages: Annotated[list[dict], operator.add]
    customer_id: str | None                          # có khi khách đăng nhập web, chia sẻ SĐT trên Telegram hoặc xác thực SĐT
    # Mức xác thực của khách: account (đăng nhập tài khoản) | telegram (chia sẻ danh bạ do Telegram xác nhận) |
    # phone (gõ SĐT khớp đơn trong chat - yếu nhất). Action Gateway dùng để quyết định thao tác nào được tự động.
    verification: str | None
    channel_user_id: str | None

    # --- Dữ liệu của lượt hiện tại (reset ở router) ---
    turn_id: str | None                              # mã lượt, gắn vào câu trả lời để khách đánh giá 👍/👎
    router: dict[str, Any]
    plan: list[str]                                  # danh sách agent cần chạy, theo thứ tự
    agent_results: dict[str, dict]                   # {agent: {"draft": str, "trace": [...], "error": str|None}}
    review: dict[str, Any]
    final_reply: str
    escalated: bool
    ticket_id: str | None
    # Quyết định của Supervisor ở lượt này: capability/workflow nào được gọi và vì sao (app/supervisor.py)
    supervisor: dict[str, Any]
    # Semantic cache: lượt này trả lời từ cache (bỏ qua agent và kiểm duyệt)
    cache_hit: dict[str, Any] | None
