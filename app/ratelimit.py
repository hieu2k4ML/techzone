"""Giới hạn tần suất (fixed window): chống spam và tránh tốn tiền API khi ai đó nhắn liên tục.

- Có REDIS_URL: INCR + EXPIRE, dùng chung cho nhiều tiến trình.
- Không có: đếm trong bộ nhớ (chỉ đúng khi chạy một tiến trình).
- Redis lỗi: cho qua (fail-open) và ghi log, không chặn khách vì sự cố hạ tầng.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from functools import lru_cache

from app.config import get_settings

log = logging.getLogger(__name__)
KEY_PREFIX = "ratelimit:"


@dataclass
class Decision:
    allowed: bool
    remaining: int
    retry_after: int  # giây đến khi cửa sổ mới bắt đầu


class MemoryRateLimiter:
    backend = "memory"

    def __init__(self) -> None:
        self._counts: dict[str, tuple[int, float]] = {}  # key -> (số lần, thời điểm hết cửa sổ)
        self._lock = threading.Lock()

    async def hit(self, key: str, limit: int, window: int) -> Decision:
        now = time.monotonic()
        with self._lock:
            if len(self._counts) > 50_000:  # dọn khoá hết hạn để không phình bộ nhớ
                self._counts = {k: v for k, v in self._counts.items() if v[1] > now}
            count, reset = self._counts.get(key, (0, now + window))
            if reset <= now:
                count, reset = 0, now + window
            count += 1
            self._counts[key] = (count, reset)
        return Decision(count <= limit, max(0, limit - count), max(1, int(reset - now + 0.999)))

    async def close(self) -> None:
        pass


class RedisRateLimiter:
    backend = "redis"

    def __init__(self, url: str) -> None:
        import redis.asyncio as redis
        self.client = redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)

    async def hit(self, key: str, limit: int, window: int) -> Decision:
        k = f"{KEY_PREFIX}{key}:{int(time.time() // window)}"
        try:
            pipe = self.client.pipeline()
            pipe.incr(k)
            pipe.expire(k, window + 1)
            count, _ = await pipe.execute()
        except Exception:
            log.exception("Redis lỗi khi kiểm tra giới hạn tần suất, cho qua")
            return Decision(True, limit, 0)
        retry = window - int(time.time()) % window
        return Decision(count <= limit, max(0, limit - count), retry)

    async def close(self) -> None:
        await self.client.aclose()


@lru_cache
def get_limiter() -> MemoryRateLimiter | RedisRateLimiter:
    url = get_settings().redis_url
    return RedisRateLimiter(url) if url else MemoryRateLimiter()
