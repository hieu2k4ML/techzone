"""Chống xử lý trùng webhook (Telegram gửi lại cùng một update khi server phản hồi chậm hoặc lỗi mạng).

- Có REDIS_URL: `SET key 1 NX EX ttl`, dùng chung được cho nhiều tiến trình/máy chủ.
- Không có: bộ nhớ có TTL và giới hạn kích thước (chỉ đúng khi chạy một tiến trình).
- Redis lỗi: ghi log và cho tin nhắn đi qua. Trả lời trùng còn hơn bỏ sót tin của khách.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from functools import lru_cache

from app.config import get_settings

log = logging.getLogger(__name__)
KEY_PREFIX = "webhook:seen:"


class MemoryDeduper:
    backend = "memory"

    def __init__(self, ttl: int, max_size: int = 100_000) -> None:
        self.ttl, self.max_size = ttl, max_size
        self._seen: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()

    async def first_seen(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            while self._seen and (len(self._seen) >= self.max_size or next(iter(self._seen.values())) <= now):
                self._seen.popitem(last=False)  # bỏ mục cũ nhất (hết hạn hoặc vượt kích thước)
            if key in self._seen:
                return False
            self._seen[key] = now + self.ttl
            return True

    async def close(self) -> None:
        pass


class RedisDeduper:
    backend = "redis"

    def __init__(self, url: str, ttl: int) -> None:
        import redis.asyncio as redis
        self.ttl = ttl
        self.client = redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)

    async def first_seen(self, key: str) -> bool:
        try:
            return bool(await self.client.set(KEY_PREFIX + key, 1, nx=True, ex=self.ttl))
        except Exception:
            log.exception("Redis lỗi khi kiểm tra trùng webhook, vẫn xử lý tin nhắn")
            return True

    async def close(self) -> None:
        await self.client.aclose()


@lru_cache
def get_deduper() -> MemoryDeduper | RedisDeduper:
    s = get_settings()
    if s.redis_url:
        log.info("Chống trùng webhook bằng Redis")
        return RedisDeduper(s.redis_url, s.webhook_dedup_ttl)
    return MemoryDeduper(s.webhook_dedup_ttl)
