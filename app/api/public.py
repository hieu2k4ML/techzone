"""API công khai: web chat, đánh giá, webhook Telegram, thông tin kênh, health."""
from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException, Path, Request
from fastapi.responses import StreamingResponse

from app import runtime
from app.channels import telegram
from app.channels.telegram import RateLimited
from app.config import get_settings
from app.dedup import get_deduper
from app.events import bus
from app.persistence import get_persistence
from app.ratelimit import get_limiter
from app.schemas import WEB_USER_ID, Channels, ChatIn, ChatOut, Conversation, FeedbackIn, FeedbackOut, HandoffOut, Health

log = logging.getLogger("app")
router = APIRouter()


def client_ip(request: Request) -> str:
    # Sau reverse proxy (nginx...) cần cấu hình uvicorn --proxy-headers để request.client là IP thật của khách
    return request.client.host if request.client else "unknown"


def _too_many(retry_after: int) -> HTTPException:
    return HTTPException(429, f"Anh/chị nhắn hơi nhanh, vui lòng thử lại sau {retry_after} giây",
                         headers={"Retry-After": str(retry_after)})


@router.post("/chat", response_model=ChatOut, tags=["web chat"])
async def chat_endpoint(body: ChatIn, request: Request):
    s = get_settings()
    ip = await get_limiter().hit(f"ip:{client_ip(request)}", s.rate_limit_ip_per_minute, 60)
    if not ip.allowed:
        raise _too_many(ip.retry_after)
    try:
        return await runtime.handle_chat(body.user_id, body.text, "web")
    except RateLimited as e:
        raise _too_many(e.retry_after) from None
    except Exception as e:
        log.exception("chat failed")
        raise HTTPException(status_code=500, detail=f"Lỗi xử lý: {type(e).__name__}") from e


@router.post("/chat/stream", tags=["web chat"], response_class=StreamingResponse)
async def chat_stream(body: ChatIn, request: Request):
    """Như POST /chat nhưng trả về Server-Sent Events: `status` (bước đang chạy) rồi `done` (ChatOut) hoặc `error`."""
    s = get_settings()
    ip = await get_limiter().hit(f"ip:{client_ip(request)}", s.rate_limit_ip_per_minute, 60)
    if not ip.allowed:
        raise _too_many(ip.retry_after)
    return StreamingResponse(runtime.stream_chat(body.user_id, body.text, "web"), media_type="text/event-stream",
                             headers=runtime.SSE_HEADERS)


@router.get("/chat/{user_id}/events", tags=["web chat"], response_class=StreamingResponse)
async def chat_events(request: Request, user_id: str = Path(pattern=WEB_USER_ID)):
    """SSE: sự kiện `conversation` mỗi khi hội thoại đổi (nhân viên trả lời, tiếp quản...), thay cho hỏi định kỳ."""
    return StreamingResponse(runtime.conversation_events(user_id, request), media_type="text/event-stream",
                             headers=runtime.SSE_HEADERS)


@router.get("/chat/{user_id}/messages", response_model=Conversation, tags=["web chat"])
def chat_messages(user_id: str = Path(pattern=WEB_USER_ID)):
    """Lịch sử của một hội thoại web (khung chat gọi định kỳ để nhận tin nhân viên trả lời)."""
    return runtime.conversation(user_id, public_meta=True)


@router.post("/chat/{user_id}/feedback", response_model=FeedbackOut, tags=["web chat"])
async def chat_feedback(body: FeedbackIn, user_id: str = Path(pattern=WEB_USER_ID)):
    if not await runtime.record_feedback(user_id, body.turn_id, body.rating, body.comment):
        raise HTTPException(404, "Không tìm thấy câu trả lời này trong hội thoại")
    return FeedbackOut(turn_id=body.turn_id, rating=body.rating)


@router.post("/chat/{user_id}/handoff", response_model=HandoffOut, tags=["web chat"])
async def chat_handoff(user_id: str = Path(pattern=WEB_USER_ID)):
    """Khách (chưa đăng nhập) bấm nút "Chuyển nhân viên"."""
    try:
        r = await runtime.request_handoff(user_id, "web")
    except LookupError:
        raise HTTPException(404, "Chưa có hội thoại") from None
    return HandoffOut(ticket_id=r["ticket_id"], already=r["already"], conversation=runtime.conversation(user_id, public_meta=True))


@router.post("/chat/{user_id}/handoff/cancel", response_model=Conversation, tags=["web chat"])
async def chat_cancel_handoff(user_id: str = Path(pattern=WEB_USER_ID)):
    """Khách (chưa đăng nhập) đổi ý, huỷ gặp nhân viên."""
    try:
        await runtime.cancel_handoff(user_id, "web")
    except LookupError:
        raise HTTPException(404, "Chưa có hội thoại") from None
    except runtime.HandoffTaken:
        raise HTTPException(409, "Nhân viên đã nhận cuộc trò chuyện, không huỷ được nữa") from None
    return runtime.conversation(user_id, public_meta=True)


@router.get("/channels", response_model=Channels, tags=["web chat"])
def channels():
    bot = runtime.state.bot
    ready = bool(bot and bot.ready)
    return Channels(telegram=ready, telegram_username=bot.username if ready else None,
                    telegram_mode=get_settings().resolved_telegram_mode() if ready else "off")


@router.post("/webhook/telegram", tags=["telegram"])
async def telegram_webhook(request: Request, background: BackgroundTasks):
    if not telegram.verify_secret(request.headers.get("X-Telegram-Bot-Api-Secret-Token")):
        raise HTTPException(status_code=401, detail="invalid secret")
    bot = runtime.state.bot
    if not bot:
        raise HTTPException(status_code=503, detail="Telegram bot chưa bật")
    # Trả 200 ngay, xử lý agent ở nền (LLM có thể mất vài giây; Telegram sẽ gửi lại nếu chờ quá lâu)
    background.add_task(bot.handle_update, await request.json())
    return {"ok": True}


@router.get("/health", response_model=Health, tags=["hệ thống"])
def health():
    from app import gemini_llm
    from app.rag import get_retriever
    bot = runtime.state.bot
    return Health(ok=True, rag_mode=get_retriever().mode, storage=get_persistence().backend,
                  extra={"webhook_dedup": get_deduper().backend, "rate_limit": get_limiter().backend,
                         "telegram": {"mode": get_settings().resolved_telegram_mode(), "ready": bool(bot and bot.ready),
                                      "username": bot.username if bot else None, "last_error": bot.last_error if bot else None},
                         "gemini_quota_cooldown": gemini_llm.cooling_down(),
                         "events": {"backend": bus.backend, "redis_listener": bus.remote_ok, "worker": bus.node}})


@router.get("/health/live", tags=["hệ thống"])
def health_live():
    """Tiến trình còn sống (Docker / load balancer dùng để khởi động lại container treo). Không chạm DB."""
    return {"ok": True}


@router.get("/health/ready", tags=["hệ thống"])
def health_ready():
    """Sẵn sàng nhận request: DB trả lời, schema đúng revision (khi DB_SCHEMA_MODE=migrations), Redis trả lời. Lỗi -> 503."""
    from fastapi.responses import JSONResponse
    checks: dict[str, str] = {}
    s, p = get_settings(), get_persistence()
    if p.pool:
        try:
            with p.pool.connection(timeout=3) as conn:
                conn.execute("SELECT 1")
            checks["database"] = "ok"
            if s.db_schema_mode == "migrations":
                from app.schema import current_revision, head_revision
                with p.pool.connection(timeout=3) as conn:
                    cur = current_revision(conn)
                checks["schema"] = "ok" if cur == head_revision() else f"revision {cur}, cần {head_revision()}"
        except Exception as e:
            checks["database"] = f"lỗi: {type(e).__name__}"
    if s.redis_url:
        try:
            _redis_ping(s.redis_url)
            checks["redis"] = "ok"
        except Exception as e:
            checks["redis"] = f"lỗi: {type(e).__name__}"
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse({"ok": ok, "checks": checks}, status_code=200 if ok else 503)


_redis_clients: dict = {}


def _redis_ping(url: str) -> None:
    import redis
    c = _redis_clients.get(url) or _redis_clients.setdefault(url, redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2))
    c.ping()


@router.get("/products", tags=["web chat"])
def products():
    """Danh mục sản phẩm (công khai): dùng cho form tạo đơn trong dashboard."""
    from app.data_store import get_store
    return [{"sku": p["sku"], "name": p["name"], "price": p["price"], "category": p["category"]}
            for p in get_store().active_products()]
