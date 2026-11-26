"""Kênh sự kiện theo hội thoại (Server-Sent Events) cho web chat.

- `bus.publish(user_id, event)` gọi được từ bất kỳ luồng nào (code đồng bộ chạy trong threadpool cũng được).
- `bus.subscribe(user_id)` trả về một asyncio.Queue nhận các sự kiện của hội thoại đó.

Sự kiện "conversation" báo hội thoại vừa đổi (nhân viên trả lời, tiếp quản / trả lại bot, thông báo chủ động...): khung chat
gọi lại API lịch sử thay vì hỏi định kỳ. Bus nằm trong bộ nhớ của tiến trình: chạy nhiều worker thì khách có thể nối vào worker
khác với nơi phát sự kiện, nên khung chat vẫn giữ một lần hỏi lại thưa (dự phòng).
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections import defaultdict
from contextlib import contextmanager
from typing import Iterator

log = logging.getLogger(__name__)

QUEUE_SIZE = 100
HEARTBEAT_S = 20


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = defaultdict(set)
        self._lock = threading.Lock()

    @contextmanager
    def subscribe(self, user_id: str) -> Iterator[asyncio.Queue]:
        q: asyncio.Queue = asyncio.Queue(QUEUE_SIZE)
        entry = (asyncio.get_running_loop(), q)
        with self._lock:
            self._subs[user_id].add(entry)
        try:
            yield q
        finally:
            with self._lock:
                self._subs[user_id].discard(entry)
                if not self._subs[user_id]:
                    del self._subs[user_id]

    def subscribers(self, user_id: str) -> int:
        with self._lock:
            return len(self._subs.get(user_id, ()))

    def publish(self, user_id: str, event: dict) -> None:
        with self._lock:
            targets = list(self._subs.get(user_id, ()))
        for loop, q in targets:
            try:
                loop.call_soon_threadsafe(_put, q, event)
            except RuntimeError:  # event loop đã đóng (server đang tắt)
                pass


def _put(q: asyncio.Queue, event: dict) -> None:
    if q.full():  # khách đọc chậm: bỏ sự kiện cũ nhất, sự kiện "conversation" sau vẫn đủ để đồng bộ lại
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            pass
    q.put_nowait(event)


bus = EventBus()


def conversation_changed(user_id: str) -> None:
    """Báo cho khung chat đang mở rằng hội thoại vừa đổi (không bao giờ làm hỏng luồng gọi)."""
    try:
        bus.publish(user_id, {"event": "conversation"})
    except Exception:
        log.exception("Không phát được sự kiện hội thoại")


def sse(event: str, data: dict | None = None) -> str:
    return f"event: {event}\ndata: {json.dumps(data or {}, ensure_ascii=False)}\n\n"
