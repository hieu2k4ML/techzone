"""Trạng thái và thao tác dùng chung giữa các router API và kênh Telegram."""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import AsyncIterator

from starlette.concurrency import run_in_threadpool

from app.channels.telegram import RateLimited, TelegramBot
from app.config import get_settings
from app.data_store import get_store
from app.events import HEARTBEAT_S, bus, conversation_changed, sse
from app.graph import chat, get_graph, link_customer
from app.observability import tracing
from app.persistence import get_persistence
from app.ratelimit import get_limiter
from app.schemas import ChatOut, Conversation

log = logging.getLogger(__name__)


class Runtime:
    def __init__(self) -> None:
        self.bot: TelegramBot | None = None
        self.loop: asyncio.AbstractEventLoop | None = None   # event loop của server (code đồng bộ gửi Telegram qua đây)
        # Mỗi khách xử lý tuần tự (tránh 2 tin nhắn cùng lúc ghi đè state của nhau)
        self.locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.tasks: set[asyncio.Task] = set()  # lượt chat dạng stream đang chạy (giữ tham chiếu để không bị thu hồi giữa chừng)


state = Runtime()


async def handle_chat(user_id: str, text: str, channel: str, customer_id: str | None = None, on_progress=None) -> dict:
    """Một tin nhắn của khách (web hoặc Telegram). Vượt giới hạn tần suất thì raise RateLimited.
    customer_id: khách đã đăng nhập tài khoản (hội thoại cus_<mã>), agent xem được đơn của khách.
    on_progress(status): báo bước đang chạy (gọi từ luồng của threadpool)."""
    s = get_settings()
    decision = await get_limiter().hit(f"user:{user_id}", s.rate_limit_user_per_minute, 60)
    if not decision.allowed:
        raise RateLimited(decision.retry_after)
    async with state.locks[user_id]:
        # Khách vãng lai trên web (chưa đăng nhập): trợ lý hướng dẫn sử dụng website.
        # Khách đã đăng nhập (cus_*) và Telegram (tg_*): chatbot chăm sóc khách hàng nhiều agent.
        if s.web_guest_bot == "guide" and channel == "web" and customer_id is None and user_id.startswith("web_"):
            from app import guide
            if on_progress:
                on_progress({"stage": "agent", "agent": "guide", "label": "Agent Hướng dẫn đang tìm hướng dẫn phù hợp"})
            return await run_in_threadpool(guide.chat, user_id, text, channel)
        return await run_in_threadpool(chat, user_id, text, None, channel, customer_id, on_progress)


class EvidenceRejected(Exception):
    """File bằng chứng không nhận (sai loại, quá lớn, video quá dài, vượt số lượng / tần suất): thông điệp cho khách."""


async def ingest_evidence(user_id: str, data: bytes, channel: str, *, customer_id: str | None = None, caption: str = "",
                          order_id: str | None = None, purpose: str | None = None, source: dict | None = None) -> dict:
    """Pipeline bằng chứng dùng chung cho Web Chat và Telegram: giới hạn tần suất -> app.evidence.service.ingest (kiểm tra,
    lưu riêng tư, OCR / hiểu ảnh, đối chiếu) -> ghi một dòng vào hội thoại để nhân viên / agent thấy khách đã gửi bằng chứng."""
    from app.evidence import service as evidence
    from app.evidence.storage import EvidenceFileError
    from app.graph import append_message
    s = get_settings()
    d = await get_limiter().hit(f"evidence:{user_id}", s.evidence_uploads_per_hour, 3600)
    if not d.allowed:
        raise EvidenceRejected(f"Anh/chị gửi nhiều file quá, vui lòng thử lại sau {d.retry_after // 60 + 1} phút")
    if customer_id is None:  # Telegram: khách đã chia sẻ SĐT thì hội thoại đã gắn mã khách
        customer_id = (await run_in_threadpool(get_persistence().conversations.get, user_id) or {}).get("customer_id")
    try:
        async with state.locks[f"evidence:{user_id}"]:
            ev = await run_in_threadpool(lambda: evidence.ingest(data, user_id=user_id, customer_id=customer_id, channel=channel,
                                                                caption=caption, order_id=order_id, purpose=purpose, source=source))
    except EvidenceFileError as e:
        raise EvidenceRejected(str(e)) from None
    if not ev.get("duplicate"):
        kind = (ev.get("files") or [{}])[0].get("kind")
        note = f"📎 Đã gửi {'video' if kind == 'video' else 'ảnh'} bằng chứng {ev['evidence_id']}" + (f": {caption.strip()[:200]}" if caption.strip() else "")
        async with state.locks[user_id]:
            await run_in_threadpool(append_message, user_id, {"role": "user", "content": note, "evidence_id": ev["evidence_id"]}, channel)
    return ev


async def stream_chat(user_id: str, text: str, channel: str, customer_id: str | None = None) -> AsyncIterator[str]:
    """Như handle_chat nhưng trả về luồng Server-Sent Events:
    `status` (bước đang chạy: phân tích, agent nào đang làm...), `done` (kết quả, cùng dạng ChatOut) hoặc `error`.

    Lượt chat chạy trong task riêng: khách đóng tab giữa chừng thì câu trả lời vẫn được xử lý xong và lưu vào hội thoại."""
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()

    def on_progress(status: dict) -> None:
        loop.call_soon_threadsafe(q.put_nowait, ("status", status))

    task = asyncio.create_task(handle_chat(user_id, text, channel, customer_id, on_progress))
    state.tasks.add(task)
    task.add_done_callback(state.tasks.discard)
    task.add_done_callback(lambda _t: loop.call_soon_threadsafe(q.put_nowait, ("end", None)))

    yield sse("status", {"stage": "received", "label": "Đã nhận tin nhắn"})
    while True:
        try:
            kind, payload = await asyncio.wait_for(q.get(), HEARTBEAT_S)
        except asyncio.TimeoutError:
            yield ": ping\n\n"  # giữ kết nối qua proxy khi agent chạy lâu
            continue
        if kind == "status":
            yield sse("status", payload)
            continue
        break
    exc = task.exception()
    if isinstance(exc, RateLimited):
        yield sse("error", {"status": 429, "detail": f"Anh/chị nhắn hơi nhanh, vui lòng thử lại sau {exc.retry_after} giây",
                            "retry_after": exc.retry_after})
    elif exc:
        log.error("stream chat failed", exc_info=exc)
        yield sse("error", {"status": 500, "detail": f"Lỗi xử lý: {type(exc).__name__}"})
    else:
        yield sse("done", ChatOut.model_validate(task.result()).model_dump(mode="json"))


async def conversation_events(user_id: str, request) -> AsyncIterator[str]:
    """Luồng SSE báo hội thoại vừa đổi (nhân viên trả lời, tiếp quản, thông báo chủ động...) thay cho hỏi định kỳ."""
    with bus.subscribe(user_id) as q:
        yield sse("ready")
        while not await request.is_disconnected():
            try:
                ev = await asyncio.wait_for(q.get(), HEARTBEAT_S)
            except asyncio.TimeoutError:
                yield ": ping\n\n"
                continue
            yield sse(ev.get("event", "conversation"), {k: v for k, v in ev.items() if k != "event"})


SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no", "Connection": "keep-alive"}


async def link_phone(user_id: str, phone: str) -> dict | None:
    cust = get_store().customer_by_phone(phone)
    if cust:
        async with state.locks[user_id]:
            await run_in_threadpool(link_customer, user_id, cust["customer_id"], "telegram")
    return cust


async def record_feedback(user_id: str, turn_id: str, rating: str, comment: str | None = None) -> bool:
    """Chỉ nhận đánh giá cho lượt thuộc đúng hội thoại của khách (không chấm hộ hội thoại người khác)."""
    repo = get_persistence().analytics
    turn = await run_in_threadpool(repo.get_turn, turn_id)
    if not turn or turn["user_id"] != user_id:
        return False
    await run_in_threadpool(repo.record_feedback, turn_id, user_id, rating, comment)
    return True


async def request_handoff(user_id: str, channel: str) -> dict:
    """Khách bấm "Chuyển nhân viên": tạo phiếu, bot ngừng tự trả lời (mode=staff, chưa ai nhận) cho tới khi nhân viên
    trả lời hoặc trả lại cho bot. Bấm lại khi đã chuyển thì không tạo phiếu mới."""
    from app.graph import append_message

    p = get_persistence()
    async with state.locks[user_id]:
        row = await run_in_threadpool(p.conversations.get, user_id)
        if not row:
            raise LookupError("Chưa có hội thoại")
        if row.get("mode") == "staff":
            return {"ticket_id": row.get("handoff_ticket"), "already": True}
        values = (await run_in_threadpool(get_graph().get_state, {"configurable": {"thread_id": user_id}})).values
        s = get_settings()
        ticket = await run_in_threadpool(get_store().add_ticket, {
            "type": "human_handoff", "reason": "customer_button", "customer_id": values.get("customer_id"),
            "channel_user_id": user_id, "last_messages": values.get("messages", [])[-10:],
            "summary": "Khách bấm nút chuyển nhân viên sau khi bot chưa trả lời được",
            "created_at": s.now().isoformat(), "status": "open",
        })
        await run_in_threadpool(p.conversations.set_mode, user_id, "staff", None)
        notice = (f"Em đã chuyển cuộc trò chuyện cho nhân viên (mã phiếu {ticket['ticket_id']}). Nhân viên sẽ trả lời ngay tại đây "
                  f"trong giờ làm việc (8h-21h). Trường hợp gấp, anh/chị gọi hotline {s.hotline} giúp em ạ.")
        await run_in_threadpool(append_message, user_id, {"role": "assistant", "content": notice}, channel)
        return {"ticket_id": ticket["ticket_id"], "already": False, "notice": notice}


class HandoffTaken(Exception):
    """Nhân viên đã nhận hội thoại: khách không huỷ được nữa."""


async def cancel_handoff(user_id: str, channel: str) -> dict:
    """Khách đổi ý, huỷ gặp nhân viên khi chưa có nhân viên nhận: bot trả lời lại, đóng phiếu chuyển nhân viên đang mở."""
    from app.graph import append_message

    p = get_persistence()
    async with state.locks[user_id]:
        row = await run_in_threadpool(p.conversations.get, user_id)
        if not row:
            raise LookupError("Chưa có hội thoại")
        if row.get("mode") == "staff" and row.get("assigned_to"):
            raise HandoffTaken()
        if row.get("mode") != "staff" and not row.get("escalated"):
            return {"cancelled": False}
        store, s = get_store(), get_settings()
        for t in await run_in_threadpool(store.list_tickets):
            if t.get("type") == "human_handoff" and t.get("channel_user_id") == user_id and t.get("status") != "resolved":
                await run_in_threadpool(store.update_ticket, t["ticket_id"], status="resolved", updated_by="customer",
                                        resolved_at=s.now().isoformat(timespec="seconds"), cancelled_by_customer=True)
        await run_in_threadpool(p.conversations.set_mode, user_id, "bot", None, True)
        notice = "Em đã huỷ yêu cầu gặp nhân viên. Anh/chị cứ tiếp tục hỏi, em hỗ trợ ngay ạ."
        await run_in_threadpool(append_message, user_id, {"role": "assistant", "content": notice}, channel)
    conversation_changed(user_id)
    return {"cancelled": True}


def conversation(user_id: str, with_trace: bool = False, public_meta: bool = False) -> Conversation:
    """Hội thoại của một khách.

    with_trace=True (API nhân viên): gắn vết xử lý đầy đủ (agent, độ trễ, token, các bước tool) vào từng câu bot trả lời.
    public_meta=True (API phía khách): chỉ gắn tên agent đã trả lời, có chuyển nhân viên không và mã phiếu.
    """
    values = get_graph().get_state({"configurable": {"thread_id": user_id}}).values
    p = get_persistence()
    row = p.conversations.get(user_id) or {}
    cid = values.get("customer_id")
    messages = [dict(m) for m in values.get("messages", [])]
    if with_trace or public_meta:
        ids = [m["turn_id"] for m in messages if m.get("role") == "assistant" and m.get("turn_id")]
        try:
            turns = p.analytics.get_turns(ids)
        except Exception:
            log.exception("Không đọc được vết xử lý")
            turns = {}
        for m in messages:
            t = turns.get(m.get("turn_id")) if m.get("role") == "assistant" else None
            if t and public_meta:
                m["agents"] = list(t.get("agents") or [])
                m["escalated"] = bool(t.get("escalated"))
                m["ticket_id"] = t.get("ticket_id")
            if t and with_trace:
                m["trace"] = {
                    "intents": list(t.get("intents") or []), "agents": list(t.get("agents") or []),
                    "confidence": t.get("confidence"), "latency_ms": t.get("latency_ms"), "tokens": t.get("tokens"),
                    "llm_calls": t.get("llm_calls"), "escalated": bool(t.get("escalated")), "failed": bool(t.get("failed")),
                    "steps": t.get("steps") or [],
                    "trace_url": tracing.trace_url(m.get("turn_id")),  # mở trace Langfuse của lượt này (khi bật tracing)
                }
    return Conversation(user_id=user_id, customer_id=cid, customer_name=get_store().customer_name(cid),
                        mode=row.get("mode") or "bot", assigned_to=row.get("assigned_to"),
                        escalated=bool(row.get("escalated")), messages=messages)
