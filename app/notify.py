"""Gửi tin cho khách ngoài luồng hỏi-đáp (thông báo chủ động đã được duyệt).

Kênh: hội thoại Telegram đã liên kết thì đẩy tin qua bot ngay; còn lại ghi vào hội thoại web của khách (khách thấy khi mở
khung chat). Hàm chạy đồng bộ trong thread (FastAPI sync endpoint / run_in_threadpool), gửi Telegram bằng cách đẩy coroutine
sang event loop chính của server.
"""
from __future__ import annotations

import asyncio
import logging

log = logging.getLogger(__name__)


def send_telegram_sync(user_id: str, text: str, timeout: float = 20) -> bool:
    from app import runtime
    from app.channels import telegram

    chat_id = telegram.chat_id_of(user_id)
    bot, loop = runtime.state.bot, runtime.state.loop
    if not chat_id or not bot or not loop or loop.is_closed():
        return False
    try:
        if asyncio.get_running_loop() is loop:  # đang ở chính event loop: không được chặn chờ
            log.warning("send_telegram_sync gọi từ event loop; bỏ qua gửi Telegram")
            return False
    except RuntimeError:
        pass  # thread không có event loop: đúng trường hợp dùng
    try:
        return bool(asyncio.run_coroutine_threadsafe(bot.client.send_text(chat_id, text), loop).result(timeout=timeout))
    except Exception:
        log.exception("Gửi thông báo Telegram thất bại")
        return False


def deliver(customer_id: str, text: str, *, kind: str = "notification", meta: dict | None = None) -> dict:
    from app.actions import _recipient_thread
    from app.graph import append_message, get_graph, link_customer

    user_id, channel = _recipient_thread(customer_id)
    if not get_graph().get_state({"configurable": {"thread_id": user_id}}).values.get("customer_id"):
        link_customer(user_id, customer_id, channel)  # hội thoại mới (cus_<mã>): gắn khách để dashboard và lần gửi sau tìm thấy
    append_message(user_id, {"role": "assistant", "content": text, "kind": kind, **({"meta": meta} if meta else {})}, channel)
    sent = send_telegram_sync(user_id, text) if channel == "telegram" else None
    return {"user_id": user_id, "channel": channel, "telegram_sent": sent}
