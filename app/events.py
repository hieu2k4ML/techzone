"""Kênh sự kiện theo hội thoại (Server-Sent Events) cho web chat, chạy được nhiều worker / nhiều máy.

- `bus.publish(user_id, event)` gọi được từ bất kỳ luồng nào (code đồng bộ chạy trong threadpool cũng được).
- `bus.subscribe(user_id)` trả về một asyncio.Queue nhận các sự kiện của hội thoại đó.

Sự kiện "conversation" báo hội thoại vừa đổi (nhân viên trả lời, tiếp quản / trả lại bot, thông báo chủ động...): khung chat
gọi lại API lịch sử thay vì hỏi định kỳ.

Nhiều worker: có REDIS_URL thì mỗi sự kiện còn được PUBLISH lên kênh Redis `<prefix>:conv:<user_id>`; mỗi worker chạy một
listener (PSUBSCRIBE) nhận sự kiện từ worker khác và giao cho khách đang nối vào mình. Sự kiện do chính worker phát được giao
cục bộ ngay và listener bỏ qua bản sao (so mã worker), nên không giao hai lần. Redis lỗi / mất kết nối: vẫn giao cục bộ, listener
tự kết nối lại; khung chat còn một lần hỏi lại thưa để dự phòng.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import uuid
from collections import defaultdict
from contextlib import contextmanager
from typing import Iterator

log = logging.getLogger(__name__)

QUEUE_SIZE = 100
HEARTBEAT_S = 20
CHANNEL_PREFIX = "techzone:conv:"


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = defaultdict(set)
        self._lock = threading.Lock()
        self.node = uuid.uuid4().hex[:12]     # mã worker: bỏ qua sự kiện của chính mình khi nhận lại từ Redis
        self._redis_url: str | None = None
        self._pub = None                      # redis.Redis đồng bộ (publish từ threadpool / event loop)
        self.remote_ok = False                # listener đang nối Redis
        self.published_remote = 0
        self.received_remote = 0

    @property
    def backend(self) -> str:
        return "redis" if self._redis_url else "memory"

    # ---------------------------------------------------------------- cục bộ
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

    def deliver_local(self, user_id: str, event: dict) -> None:
        with self._lock:
            targets = list(self._subs.get(user_id, ()))
        for loop, q in targets:
            try:
                loop.call_soon_threadsafe(_put, q, event)
            except RuntimeError:  # event loop đã đóng (server đang tắt)
                pass

    def publish(self, user_id: str, event: dict) -> None:
        self.deliver_local(user_id, event)
        if self._pub is not None:
            try:
                self._pub.publish(CHANNEL_PREFIX + user_id, json.dumps({"node": self.node, "event": event}, ensure_ascii=False))
                self.published_remote += 1
            except Exception as e:  # Redis lỗi: khách nối cùng worker vẫn nhận; worker khác dựa vào lần hỏi lại dự phòng
                log.warning("Không phát được sự kiện lên Redis: %s", type(e).__name__)

    # ---------------------------------------------------------------- Redis
    def attach_redis(self, url: str) -> None:
        import redis
        self._redis_url = url
        self._pub = redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)

    def detach_redis(self) -> None:
        if self._pub is not None:
            try:
                self._pub.close()
            except Exception:
                pass
        self._pub, self._redis_url, self.remote_ok = None, None, False

    def handle_remote(self, data: bytes | str) -> None:
        """Một tin nhận từ Redis: giao cho khách nối vào worker này (bỏ qua tin do chính worker phát)."""
        try:
            msg = json.loads(data)
        except (TypeError, ValueError):
            return
        if not isinstance(msg, dict) or msg.get("node") == self.node:
            return
        channel_user = msg.get("user_id")
        if channel_user and isinstance(msg.get("event"), dict):
            self.received_remote += 1
            self.deliver_local(channel_user, msg["event"])

    async def listen(self, stop: asyncio.Event | None = None) -> None:
        """Listener nền: PSUBSCRIBE mọi hội thoại, tự kết nối lại khi Redis lỗi (chờ tăng dần tới 30 giây)."""
        import redis.asyncio as aredis
        delay = 1.0
        while not (stop and stop.is_set()):
            client = aredis.Redis.from_url(self._redis_url, socket_connect_timeout=3)
            pubsub = client.pubsub()
            try:
                await pubsub.psubscribe(CHANNEL_PREFIX + "*")
                self.remote_ok, delay = True, 1.0
                log.info("Kênh sự kiện: nhận sự kiện từ worker khác qua Redis Pub/Sub (worker %s)", self.node)
                while not (stop and stop.is_set()):
                    m = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                    if m and m.get("type") == "pmessage":
                        ch = m["channel"].decode() if isinstance(m["channel"], bytes) else m["channel"]
                        try:
                            payload = json.loads(m["data"])
                            payload["user_id"] = ch[len(CHANNEL_PREFIX):]
                            self.handle_remote(json.dumps(payload))
                        except (TypeError, ValueError):
                            continue
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.remote_ok = False
                log.warning("Kênh sự kiện Redis mất kết nối (%s), thử lại sau %.0fs", type(e).__name__, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)
            finally:
                self.remote_ok = False
                try:
                    await pubsub.aclose()
                    await client.aclose()
                except Exception:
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
