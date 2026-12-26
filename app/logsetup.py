"""Cấu hình log: dạng chữ cho máy dev, JSON một dòng cho production (LOG_FORMAT=json) để Docker / Loki / CloudWatch gom được.

Mỗi request có mã `request_id` (lấy từ header X-Request-ID của reverse proxy nếu hợp lệ, không thì tự sinh), gắn vào mọi dòng
log trong request đó và trả lại ở header X-Request-ID, nên khách / nhân viên báo lỗi kèm mã là tìm được log.
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
QUIET_PATHS = ("/health/live", "/health/ready")  # healthcheck mỗi vài giây: không ghi access log


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id.get() or "-"
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {"ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
               "level": record.levelname, "logger": record.name, "msg": record.getMessage()}
        rid = getattr(record, "request_id", "-")
        if rid != "-":
            out["request_id"] = rid
        for k in ("method", "path", "status", "duration_ms", "client"):
            if hasattr(record, k):
                out[k] = getattr(record, k)
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False)


def configure(fmt: str = "text", level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.addFilter(_RequestIdFilter())
    if fmt == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s]: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx log URL ở mức INFO, mà URL Telegram chứa bot token
    logging.getLogger("uvicorn.access").disabled = True   # đã có access log riêng (kèm request_id, thời gian xử lý)


def new_request_id(incoming: str | None) -> str:
    return incoming if incoming and _VALID_ID.match(incoming) else uuid.uuid4().hex[:16]


class RequestLogMiddleware:
    """ASGI middleware (không dùng BaseHTTPMiddleware để không chặn luồng SSE): gán request_id, ghi một dòng access log."""

    def __init__(self, app) -> None:
        self.app = app
        self.log = logging.getLogger("app.access")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        rid = new_request_id(headers.get("x-request-id"))
        token = request_id.set(rid)
        start, status = time.perf_counter(), 500

        async def send_wrapper(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", rid.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            path = scope.get("path", "")
            if path not in QUIET_PATHS:
                ms = round((time.perf_counter() - start) * 1000, 1)
                client = (scope.get("client") or ("-",))[0]
                lvl = logging.WARNING if status >= 500 else logging.INFO
                # không ghi query string: có thể chứa chữ ký thanh toán / token
                self.log.log(lvl, "%s %s %s %.1fms", scope.get("method"), path, status, ms,
                             extra={"method": scope.get("method"), "path": path, "status": status, "duration_ms": ms, "client": client})
            request_id.reset(token)
