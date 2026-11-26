"""Tài khoản khách hàng: đăng ký, đăng nhập, xem đơn, chat khi đã đăng nhập.

Hội thoại của khách đăng nhập có mã cố định cus_<mã khách> (không phụ thuộc trình duyệt), agent biết ngay khách là ai
nên tra được đơn của chính khách mà không cần hỏi số điện thoại. Khách chưa đăng nhập vẫn chat được (hội thoại web_*).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from app import runtime
from app.api.public import client_ip, log
from app.auth import authenticate_customer, create_customer_token, current_customer, hash_password
from app.channels.telegram import RateLimited
from app.config import get_settings
from app.data_store import get_store, normalize_phone
from app.persistence import get_persistence
from app.ratelimit import get_limiter
from app.schemas import (ChatOut, Conversation, CustomerChatIn, CustomerLogin, CustomerLoginOut, CustomerOut, CustomerRegister,
                         FeedbackIn, FeedbackOut, HandoffOut, Order)

router = APIRouter(prefix="/customer", tags=["tài khoản khách hàng"])


def thread_of(customer: dict) -> str:
    return f"cus_{customer['customer_id']}"


@router.post("/register", response_model=CustomerLoginOut, status_code=201)
async def register(body: CustomerRegister, request: Request):
    s = get_settings()
    d = await get_limiter().hit(f"register:{client_ip(request)}", s.rate_limit_register_per_hour, 3600)
    if not d.allowed:
        raise HTTPException(429, f"Đăng ký quá nhiều lần, thử lại sau {d.retry_after // 60 + 1} phút", headers={"Retry-After": str(d.retry_after)})
    try:
        cust = await run_in_threadpool(get_persistence().customers.create, body.name.strip(), normalize_phone(body.phone),
                                       body.email.strip().lower() if body.email else None, hash_password(body.password))
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    token, exp = create_customer_token(cust)
    return CustomerLoginOut(access_token=token, expires_at=exp, customer=cust)


@router.post("/login", response_model=CustomerLoginOut)
async def login(body: CustomerLogin, request: Request):
    d = await get_limiter().hit(f"login:{client_ip(request)}", get_settings().rate_limit_login_per_5min, 300)
    if not d.allowed:
        raise HTTPException(429, f"Đăng nhập sai quá nhiều lần, thử lại sau {d.retry_after} giây", headers={"Retry-After": str(d.retry_after)})
    cust = await run_in_threadpool(authenticate_customer, body.login, body.password)
    if not cust:
        raise HTTPException(401, "Sai số điện thoại/email hoặc mật khẩu")
    token, exp = create_customer_token(cust)
    return CustomerLoginOut(access_token=token, expires_at=exp, customer=cust)


@router.get("/me", response_model=CustomerOut)
def me(customer: dict = Depends(current_customer)):
    return customer


@router.get("/orders", response_model=list[Order])
def my_orders(customer: dict = Depends(current_customer)):
    return get_store().orders_of(customer["customer_id"])


@router.post("/chat", response_model=ChatOut)
async def chat(body: CustomerChatIn, customer: dict = Depends(current_customer)):
    try:
        return await runtime.handle_chat(thread_of(customer), body.text, "web", customer["customer_id"])
    except RateLimited as e:
        raise HTTPException(429, f"Anh/chị nhắn hơi nhanh, vui lòng thử lại sau {e.retry_after} giây",
                            headers={"Retry-After": str(e.retry_after)}) from None
    except Exception as e:
        log.exception("customer chat failed")
        raise HTTPException(500, f"Lỗi xử lý: {type(e).__name__}") from e


@router.post("/chat/stream", response_class=StreamingResponse)
async def chat_stream(body: CustomerChatIn, customer: dict = Depends(current_customer)):
    """Như POST /customer/chat nhưng trả về Server-Sent Events (`status`, rồi `done` hoặc `error`)."""
    return StreamingResponse(runtime.stream_chat(thread_of(customer), body.text, "web", customer["customer_id"]),
                             media_type="text/event-stream", headers=runtime.SSE_HEADERS)


@router.get("/chat/events", response_class=StreamingResponse)
async def chat_events(request: Request, customer: dict = Depends(current_customer)):
    """SSE: sự kiện `conversation` mỗi khi hội thoại của khách đổi."""
    return StreamingResponse(runtime.conversation_events(thread_of(customer), request), media_type="text/event-stream",
                             headers=runtime.SSE_HEADERS)


@router.get("/chat/messages", response_model=Conversation)
def chat_messages(customer: dict = Depends(current_customer)):
    return runtime.conversation(thread_of(customer), public_meta=True)


@router.post("/chat/handoff", response_model=HandoffOut)
async def chat_handoff(customer: dict = Depends(current_customer)):
    tid = thread_of(customer)
    try:
        r = await runtime.request_handoff(tid, "web")
    except LookupError:
        raise HTTPException(404, "Chưa có hội thoại") from None
    return HandoffOut(ticket_id=r["ticket_id"], already=r["already"], conversation=runtime.conversation(tid, public_meta=True))


@router.post("/chat/feedback", response_model=FeedbackOut)
async def chat_feedback(body: FeedbackIn, customer: dict = Depends(current_customer)):
    if not await runtime.record_feedback(thread_of(customer), body.turn_id, body.rating, body.comment):
        raise HTTPException(404, "Không tìm thấy câu trả lời này trong hội thoại")
    return FeedbackOut(turn_id=body.turn_id, rating=body.rating)
