"""Tài khoản khách hàng: đăng ký, đăng nhập, xem đơn, chat khi đã đăng nhập.

Hội thoại của khách đăng nhập có mã cố định cus_<mã khách> (không phụ thuộc trình duyệt), agent biết ngay khách là ai
nên tra được đơn của chính khách mà không cần hỏi số điện thoại. Khách chưa đăng nhập vẫn chat được (hội thoại web_*).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from app import actions, audit, checkout, runtime
from app.actions import Actor
from app.api.public import client_ip, log
from app.auth import authenticate_customer, create_customer_token, current_customer, hash_password
from app.channels.telegram import RateLimited
from app.config import get_settings
from app.data_store import get_store, normalize_phone
from app.persistence import get_persistence
from app.ratelimit import get_limiter
from app.payments import service as payments
from app.schemas import (CancelIn, ChatOut, CheckoutIn, Conversation, CustomerChatIn, CustomerLogin, CustomerLoginOut, CustomerOut, CustomerRegister,
                         FeedbackIn, FeedbackOut, HandoffOut, Order, PayIn)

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
    await run_in_threadpool(audit.record, f"customer:{cust['customer_id']}", "customer.register", ip=client_ip(request),
                            customer_id=cust["customer_id"])
    token, exp = create_customer_token(cust)
    return CustomerLoginOut(access_token=token, expires_at=exp, customer=cust)


@router.post("/login", response_model=CustomerLoginOut)
async def login(body: CustomerLogin, request: Request):
    d = await get_limiter().hit(f"login:{client_ip(request)}", get_settings().rate_limit_login_per_5min, 300)
    if not d.allowed:
        raise HTTPException(429, f"Đăng nhập sai quá nhiều lần, thử lại sau {d.retry_after} giây", headers={"Retry-After": str(d.retry_after)})
    cust = await run_in_threadpool(authenticate_customer, body.login, body.password)
    if not cust:
        await run_in_threadpool(audit.record, "customer:?", "customer.login", outcome="failed", ip=client_ip(request),
                                detail={"login": body.login[:60]})  # SĐT / email được che trong nhật ký
        raise HTTPException(401, "Sai số điện thoại/email hoặc mật khẩu")
    await run_in_threadpool(audit.record, f"customer:{cust['customer_id']}", "customer.login", ip=client_ip(request),
                            customer_id=cust["customer_id"])
    token, exp = create_customer_token(cust)
    return CustomerLoginOut(access_token=token, expires_at=exp, customer=cust)


@router.get("/me", response_model=CustomerOut)
def me(customer: dict = Depends(current_customer)):
    return customer


@router.get("/orders", response_model=list[Order])
def my_orders(customer: dict = Depends(current_customer)):
    return [_customer_view(o) for o in get_store().orders_of(customer["customer_id"])]


def _customer_view(order: dict) -> dict:
    out = {k: v for k, v in order.items() if k not in ("allocations", "checkout_id", "restocked")}
    waiting = order.get("payment_status") == "awaiting_payment" and order.get("status") != "cancelled"
    if waiting and order.get("payment_method") == "bank_transfer":
        out["bank"] = checkout.bank_instructions(order)
    if payments.is_online(order.get("payment_method")) or order.get("payment_txn"):
        out["payment"] = payments.summary(order)
    return out


async def _start_payment(order: dict, provider: str, request: Request) -> dict:
    try:
        return await run_in_threadpool(payments.start, order, provider, client_ip(request))
    except payments.PaymentError as e:
        raise HTTPException(409, str(e)) from None


@router.post("/orders", status_code=201)
async def place_order(body: CheckoutIn, request: Request, customer: dict = Depends(current_customer)):
    """Khách đặt hàng: giá và phí ship tính lại ở server, giữ hàng ngay (trừ tồn kho). Gửi lại cùng checkout_id trả về đơn cũ.
    Chọn VNPay / MoMo: kèm `payment_start.payment_url` để chuyển khách sang cổng thanh toán."""
    d = await get_limiter().hit(f"order:{customer['customer_id']}", get_settings().rate_limit_orders_per_hour, 3600)
    if not d.allowed:
        raise HTTPException(429, f"Anh/chị đặt quá nhiều đơn, thử lại sau {d.retry_after // 60 + 1} phút",
                            headers={"Retry-After": str(d.retry_after)})
    try:
        order = await run_in_threadpool(checkout.place_order, customer, body.model_dump())
    except checkout.CheckoutError as e:
        raise HTTPException(409, str(e)) from None
    out = _customer_view(order)
    if payments.is_online(order.get("payment_method")) and order.get("payment_status") == "awaiting_payment":
        try:  # đơn đã tạo và giữ hàng; cổng lỗi thì khách bấm "Thanh toán lại" ở trang kết quả / Tài khoản
            out["payment_start"] = await _start_payment(order, order["payment_method"], request)
        except HTTPException as e:
            out["payment_error"] = e.detail
        out["payment"] = payments.summary(order)
    return out


@router.post("/orders/{order_id}/pay")
async def pay_order(order_id: str, body: PayIn, request: Request, customer: dict = Depends(current_customer)):
    """Tạo giao dịch thanh toán mới cho đơn chờ thanh toán (link cũ hết hạn, khách huỷ ở cổng, đổi VNPay <-> MoMo)."""
    d = await get_limiter().hit(f"pay:{customer['customer_id']}", 20, 3600)
    if not d.allowed:
        raise HTTPException(429, "Anh/chị thử thanh toán quá nhiều lần, vui lòng thử lại sau",
                            headers={"Retry-After": str(d.retry_after)})
    order = get_store().get_order(order_id.strip().upper())
    if not order or order["customer_id"] != customer["customer_id"]:
        raise HTTPException(404, "Không tìm thấy đơn hàng")
    return await _start_payment(order, body.provider, request)


@router.get("/orders/{order_id}")
def my_order(order_id: str, customer: dict = Depends(current_customer)):
    order = get_store().get_order(order_id)
    if not order or order["customer_id"] != customer["customer_id"]:
        raise HTTPException(404, "Không tìm thấy đơn hàng")
    return _customer_view(order)


@router.post("/orders/{order_id}/cancel")
async def cancel_order(order_id: str, body: CancelIn, customer: dict = Depends(current_customer)):
    """Khách tự huỷ đơn chưa bàn giao vận chuyển. Đi qua Action Gateway (kiểm tra chủ đơn, trạng thái, ghi nhật ký,
    tự yêu cầu hoàn tiền nếu đã trả trước)."""
    actor = Actor.bot("customer_portal", customer["customer_id"], "account")
    params = {"order_id": order_id.strip().upper(), "customer_confirmed": True, "reason": body.reason or "Khách tự huỷ trên website"}
    rec = await run_in_threadpool(actions.request, "order.cancel", params, actor,
                                  idempotency_key=f"web-cancel:{params['order_id']}")
    if rec["status"] in ("blocked", "denied", "failed"):
        failed = [c["detail"] for c in rec.get("checks") or [] if c.get("blocking", True) and not c.get("ok")]
        if any(c["name"] in ("order_exists", "ownership") and not c["ok"] for c in rec.get("checks") or []):
            raise HTTPException(404, "Không tìm thấy đơn hàng")
        raise HTTPException(409, "; ".join(failed) or (rec.get("result") or {}).get("error") or rec.get("note") or "Không huỷ được đơn")
    return {"status": rec["status"], "order": _customer_view(get_store().get_order(params["order_id"])),
            "refund": (rec.get("result") or {}).get("refund")}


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


@router.post("/chat/handoff/cancel", response_model=Conversation)
async def chat_cancel_handoff(customer: dict = Depends(current_customer)):
    tid = thread_of(customer)
    try:
        await runtime.cancel_handoff(tid, "web")
    except LookupError:
        raise HTTPException(404, "Chưa có hội thoại") from None
    except runtime.HandoffTaken:
        raise HTTPException(409, "Nhân viên đã nhận cuộc trò chuyện, không huỷ được nữa") from None
    return runtime.conversation(tid, public_meta=True)


@router.post("/chat/feedback", response_model=FeedbackOut)
async def chat_feedback(body: FeedbackIn, customer: dict = Depends(current_customer)):
    if not await runtime.record_feedback(thread_of(customer), body.turn_id, body.rating, body.comment):
        raise HTTPException(404, "Không tìm thấy câu trả lời này trong hội thoại")
    return FeedbackOut(turn_id=body.turn_id, rating=body.rating)
