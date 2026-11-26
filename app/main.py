"""FastAPI server.

Chạy:  uvicorn app.main:app --reload --port 8000      (tài liệu API: http://localhost:8000/docs)

app/api/public.py       web chat, đánh giá 👍/👎, webhook Telegram, /channels, /health
app/api/auth_routes.py  nhân viên / admin: /auth/login (portal staff|admin), /auth/register, /auth/admin/register (mã mời)
app/api/customer_routes.py  khách hàng: /customer/register, /customer/login, /customer/orders (xem, đặt, huỷ), /customer/chat
app/api/shop_routes.py  cửa hàng công khai: /shop/products, /shop/options, /shop/quote
app/api/admin.py        /admin/* (cần đăng nhập): thống kê, phiếu, hoàn tiền, hội thoại, tiếp quản, tài khoản nhân viên
app/api/ops_routes.py   /admin/* AI vận hành: phê duyệt (Action Gateway), ca tự động, counterfactual, cảnh báo chủ động,
                        nguyên nhân gốc, lỗ hổng tri thức, Supervisor vận hành, semantic cache
"""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool

from app import devguard, media, runtime
from app.api import admin, auth_routes, customer_routes, insights_routes, ops_routes, public, shop_routes
from app.auth import ensure_bootstrap_admin
from app.channels import telegram
from app.config import get_settings
from app.dedup import get_deduper
from app.persistence import get_persistence
from app.ratelimit import get_limiter

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx log URL ở mức INFO, mà URL Telegram chứa bot token
log = logging.getLogger("app")


def _start_telegram() -> tuple[telegram.TelegramBot | None, asyncio.Task | None]:
    s = get_settings()
    mode = s.resolved_telegram_mode()
    if mode == "off":
        log.info("Telegram: tắt (chưa đặt TELEGRAM_BOT_TOKEN)")
        return None, None
    bot = telegram.TelegramBot(telegram.TelegramClient(s.telegram_bot_token, s.telegram_api_base),
                               on_chat=runtime.handle_chat, on_link_phone=runtime.link_phone,
                               first_seen=get_deduper().first_seen, on_feedback=runtime.record_feedback,
                               on_handoff=runtime.request_handoff)
    # Kết nối ở nền (tự thử lại khi Telegram lỗi tạm thời / 429), không chặn server khởi động; web chat chạy ngay
    task = asyncio.create_task(bot.run(mode, webhook_url=s.telegram_webhook_url, webhook_secret=s.telegram_webhook_secret,
                                       poll_timeout=s.telegram_poll_timeout))
    return bot, task


async def _ops_autopilot() -> None:
    """Supervisor vận hành chạy nền: mỗi chu kỳ đọc tín hiệu và tự quyết định có quét chủ động / phân tích nguyên nhân /
    tìm lỗ hổng tri thức hay không (app/workflows/ops.py)."""
    from app.workflows import ops
    s = get_settings()
    await asyncio.sleep(30)  # để server khởi động xong, RAG index sẵn sàng
    while True:
        try:
            out = await run_in_threadpool(ops.run_cycle, "schedule")
            ran = [r["capability"] for r in out.get("runs", [])]
            if ran:
                log.info("Supervisor vận hành đã chạy: %s", ", ".join(ran))
        except Exception:
            log.exception("Supervisor vận hành: chu kỳ lỗi")
        await asyncio.sleep(max(30, s.ops_interval_seconds))


@asynccontextmanager
async def lifespan(_: FastAPI):
    s = get_settings()
    # worker của reloader / nhiều worker (hoặc scripts/dev.py truyền DEV_PARENT_PID): tự thoát khi tiến trình cha dừng
    dev_parent = os.getenv("DEV_PARENT_PID")
    if dev_parent:
        # theo dõi cả script dev lẫn cha trực tiếp (trên Windows là trình khởi chạy python của .venv, bị dừng cứng khi tắt quá lâu)
        devguard.watch_parent(int(dev_parent))
        devguard.watch_parent(os.getppid())
    if dev_parent or devguard.watch_parent():
        log.info("Worker sẽ tự thoát khi tiến trình cha dừng (chống worker mồ côi giữ cổng / bot Telegram)")
    runtime.state.loop = asyncio.get_running_loop()
    p = await run_in_threadpool(get_persistence)  # kết nối DB ngay khi khởi động (lỗi cấu hình sẽ báo sớm)
    await run_in_threadpool(ensure_bootstrap_admin, p.staff)
    if not s.jwt_secret:
        log.warning("Chưa đặt JWT_SECRET: nhân viên phải đăng nhập lại mỗi lần khởi động server")
    dedup, limiter = get_deduper(), get_limiter()
    log.info("Kho lưu trữ: %s, chống trùng: %s, giới hạn tần suất: %s", p.backend, dedup.backend, limiter.backend)
    runtime.state.bot, task = _start_telegram()
    ops_task = asyncio.create_task(_ops_autopilot()) if s.ops_autopilot else None
    yield
    for t in (task, ops_task):
        if t:
            t.cancel()
            with suppress(asyncio.CancelledError):
                await t
    if runtime.state.bot:
        await runtime.state.bot.client.close()
        runtime.state.bot = None
    await dedup.close()
    await limiter.close()
    p.close()


app = FastAPI(title="Multi-Agent Customer Support", version="0.5.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("FRONTEND_ORIGINS", "http://localhost:3000").split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Retry-After"],
)
app.include_router(public.router)
app.include_router(auth_routes.router)
app.include_router(customer_routes.router)
app.include_router(shop_routes.router)
app.mount("/media", media.static_app(), name="media")  # ảnh sản phẩm tải lên (app/media.py)
app.include_router(admin.router)
app.include_router(ops_routes.router)
app.include_router(insights_routes.router)
