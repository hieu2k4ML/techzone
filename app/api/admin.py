"""Dashboard nhân viên. Mọi endpoint yêu cầu đăng nhập; quản lý tài khoản chỉ dành cho admin."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from app import actions, media, runtime
from app.actions import ActionError, Actor, Conflict, NotFound, PermissionDenied
from app.analytics import summarize
from app.auth import current_staff, hash_password, require_admin
from app.channels import telegram
from app.config import get_settings
from app.data_store import get_store
from app.events import conversation_changed
from app.graph import append_message, get_graph
from app.persistence import get_persistence
from app.ratelimit import get_limiter
from app.schemas import (Analytics, Conversation, ConversationSummary, CustomerOut, Order, OrderCreate, OrderStatusUpdate,
                         ProductCreate, ProductOut, ProductUpdate,
                         RefundDecision, RefundRequest, StaffApprove, StaffCreate, StaffOut, StaffReply, StaffUpdate, Stats,
                         SuggestOut, Ticket, TicketUpdate)

router = APIRouter(prefix="/admin", tags=["dashboard"], dependencies=[Depends(current_staff)])


# ------------------------------------------------------------------ tổng quan
@router.get("/stats", response_model=Stats)
def stats():
    s = get_store()
    tickets, refunds = s.ticket_counts(), s.refund_counts()
    p = get_persistence()
    convs = p.conversations
    rows = convs.list(limit=1000)
    from app.workflows import proactive
    case_counts = p.cases.count_by_status()
    return Stats(pending_staff=sum(bool(r.get("pending")) for r in p.staff.list()),
                 waiting_handoff=sum(r.get("mode") == "staff" and not r.get("assigned_to") for r in rows),
                 open_tickets=sum(n for st, n in tickets.items() if st != "resolved"),
                 pending_refunds=refunds.get("pending_human_review", 0),
                 conversations=convs.count(), total_tickets=sum(tickets.values()),
                 staff_mode_conversations=sum(r.get("mode") == "staff" for r in convs.list(limit=1000)),
                 pending_approvals=actions.pending_count(), open_alerts=proactive.open_count(),
                 open_cases=case_counts.get("awaiting_customer", 0) + case_counts.get("awaiting_approval", 0))


@router.get("/analytics", response_model=Analytics)
def analytics(days: int = Query(7, ge=1, le=90)):
    return summarize(get_persistence().analytics, days, get_settings().report_tz_offset_hours)


@router.get("/audit", dependencies=[Depends(require_admin)])
def audit_log(actor: str | None = Query(None, max_length=80), action: str | None = Query(None, max_length=80),
              outcome: str | None = Query(None, pattern="^(ok|failed|denied)$"), limit: int = Query(200, ge=1, le=1000)):
    """Nhật ký bảo mật (chỉ quản trị viên): đăng nhập, quản lý nhân viên, thao tác quản trị, lần bị từ chối quyền."""
    from app import audit
    return audit.query(actor=actor, action=action, outcome=outcome, limit=limit)


# ------------------------------------------------------------------ phiếu
@router.get("/tickets", response_model=list[Ticket])
def list_tickets():
    return get_store().list_tickets()


@router.patch("/tickets/{ticket_id}", response_model=Ticket)
def update_ticket(ticket_id: str, body: TicketUpdate, staff: dict = Depends(current_staff)):
    changes = {"status": body.status, "updated_by": staff["username"]}
    if body.status == "resolved":  # mốc đóng phiếu: dùng đo thời gian xử lý + khách có quay lại khiếu nại không (app/insights)
        changes["resolved_at"] = get_settings().now().isoformat(timespec="seconds")
    t = get_store().update_ticket(ticket_id, **changes)
    if not t:
        raise HTTPException(404, "Không tìm thấy phiếu")
    return t


# ------------------------------------------------------------------ hoàn tiền
@router.get("/refunds", response_model=list[RefundRequest])
def list_refunds():
    return get_store().list_refund_requests()


@router.patch("/refunds/{request_id}", response_model=RefundRequest)
def decide_refund(request_id: str, body: RefundDecision, staff: dict = Depends(current_staff)):
    """Duyệt / từ chối hoàn tiền. Yêu cầu tạo qua Action Gateway thì duyệt qua gateway (kiểm tra lại điều kiện, phân quyền theo
    số tiền, không tự duyệt yêu cầu của mình); bản ghi cũ thì cập nhật trực tiếp nhưng vẫn áp ngưỡng quyền quản trị viên."""
    store = get_store()
    r = store.get_refund_request(request_id)
    if not r:
        raise HTTPException(404, "Không tìm thấy yêu cầu")
    if r.get("action_id"):
        try:
            (actions.approve if body.action == "approve" else actions.reject)(r["action_id"], staff, body.note)
        except ActionError as e:
            code = 403 if isinstance(e, PermissionDenied) else 409 if isinstance(e, Conflict) else 404 if isinstance(e, NotFound) else 400
            raise HTTPException(code, str(e)) from None
        return store.get_refund_request(request_id)
    if (r.get("amount") or 0) > get_settings().approval_admin_threshold_vnd and staff.get("role") != "admin":
        raise HTTPException(403, "Khoản hoàn này vượt ngưỡng, cần quản trị viên duyệt")
    status = "approved_pending_return" if body.action == "approve" else "rejected"
    r = store.update_refund_request(request_id, expect_status="pending_human_review", status=status, staff_note=body.note,
                                    decided_by=staff["username"])
    if r:
        return r
    raise HTTPException(409, "Yêu cầu này không ở trạng thái chờ duyệt")


# ------------------------------------------------------------------ hội thoại
@router.get("/conversations", response_model=list[ConversationSummary])
def list_conversations(limit: int = Query(200, ge=1, le=1000)):
    store = get_store()
    rows = get_persistence().conversations.list(limit=limit)
    return [{**r, "customer_name": store.customer_name(r.get("customer_id"))} for r in rows]


@router.get("/conversations/{user_id}", response_model=Conversation)
def get_conversation(user_id: str):
    return runtime.conversation(user_id, with_trace=True)


def _set_mode(user_id: str, mode: str, assigned_to: str | None, clear_escalated: bool = False) -> None:
    if not get_persistence().conversations.set_mode(user_id, mode, assigned_to, clear_escalated):
        raise HTTPException(404, "Chưa có hội thoại với khách này")
    conversation_changed(user_id)  # khung chat của khách đổi trạng thái "nhân viên đang hỗ trợ" ngay


@router.post("/conversations/{user_id}/takeover", response_model=Conversation)
async def takeover(user_id: str, staff: dict = Depends(current_staff)):
    """Nhân viên tiếp quản: bot ngừng tự trả lời hội thoại này cho đến khi trả lại cho bot."""
    async with runtime.state.locks[user_id]:
        await run_in_threadpool(_set_mode, user_id, "staff", staff["username"], True)  # đã có người nhận: hết "cần người hỗ trợ"
    return runtime.conversation(user_id, with_trace=True)


@router.post("/conversations/{user_id}/release", response_model=Conversation)
async def release(user_id: str):
    """Trả lại cho bot: nhân viên đã xử lý xong nên hội thoại hết ở trạng thái "cần người hỗ trợ"."""
    async with runtime.state.locks[user_id]:
        await run_in_threadpool(_set_mode, user_id, "bot", None, True)
    return runtime.conversation(user_id, with_trace=True)


@router.post("/conversations/{user_id}/suggest", response_model=SuggestOut)
async def suggest_reply(user_id: str, staff: dict = Depends(current_staff)):
    """AI soạn 2-3 bản nháp trả lời khách (có trích nguồn tài liệu) cho nhân viên chọn / sửa. Không gửi gì cho khách."""
    from app import suggest

    d = await get_limiter().hit(f"suggest:{staff['username']}", get_settings().rate_limit_suggest_per_minute, 60)
    if not d.allowed:
        raise HTTPException(429, f"Gợi ý quá nhanh, thử lại sau {d.retry_after} giây", headers={"Retry-After": str(d.retry_after)})
    values = (await run_in_threadpool(get_graph().get_state, {"configurable": {"thread_id": user_id}})).values
    if not values:
        raise HTTPException(404, "Chưa có hội thoại với khách này")
    try:
        return await run_in_threadpool(suggest.suggest, user_id, values)
    except suggest.SuggestError as e:
        raise HTTPException(503 if e.__cause__ else 409, str(e)) from None


@router.post("/reply", response_model=Conversation)
async def staff_reply(body: StaffReply, staff: dict = Depends(current_staff)):
    """Nhân viên trả lời khách: lưu vào hội thoại (agent biết ngữ cảnh, web chat tự hiện), gửi qua Telegram nếu là khách Telegram.
    Trả lời cũng là tiếp quản: bot ngừng tự trả lời để không chen ngang nhân viên."""
    if not get_graph().get_state({"configurable": {"thread_id": body.user_id}}).values:
        raise HTTPException(404, "Chưa có hội thoại với khách này")
    row = get_persistence().conversations.get(body.user_id) or {}
    channel = row.get("channel", "web")
    async with runtime.state.locks[body.user_id]:
        await run_in_threadpool(append_message, body.user_id,
                                {"role": "staff", "content": body.text, "staff_name": staff["name"]}, channel)
        if row.get("mode") != "staff" or not row.get("assigned_to"):  # trả lời = nhận hội thoại (kể cả đang chờ nhân viên)
            await run_in_threadpool(_set_mode, body.user_id, "staff", staff["username"], True)
    chat_id = telegram.chat_id_of(body.user_id)
    if chat_id:
        bot = runtime.state.bot
        text = f"{staff['name']} ({get_settings().store_name}): {body.text}"
        if not bot or not await bot.client.send_text(chat_id, text):
            raise HTTPException(502, "Đã lưu tin nhắn nhưng gửi qua Telegram thất bại (bot chưa bật hoặc khách đã chặn bot)")
    return runtime.conversation(body.user_id, with_trace=True)


# ------------------------------------------------------------------ tài khoản nhân viên (chỉ admin)
@router.get("/staff", response_model=list[StaffOut], dependencies=[Depends(require_admin)])
def list_staff():
    return get_persistence().staff.list()


@router.post("/staff", response_model=StaffOut, status_code=201, dependencies=[Depends(require_admin)])
def create_staff(body: StaffCreate):
    try:
        return get_persistence().staff.create(body.username, body.name, body.role, hash_password(body.password))
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@router.patch("/staff/{username}", response_model=StaffOut)
def update_staff(username: str, body: StaffUpdate, me: dict = Depends(require_admin)):
    if username.lower() == me["username"] and (body.active is False or body.role == "agent"):
        raise HTTPException(400, "Không thể tự khoá hoặc tự hạ quyền tài khoản đang đăng nhập")
    changes = body.model_dump(exclude_none=True)
    if changes.get("active"):
        changes["pending"] = False  # mở khoá một tài khoản chờ duyệt = duyệt luôn
    if "password" in changes:
        changes["password_hash"] = hash_password(changes.pop("password"))
    row = get_persistence().staff.update(username, changes)
    if not row:
        raise HTTPException(404, "Không tìm thấy nhân viên")
    return row


@router.post("/staff/{username}/approve", response_model=StaffOut, dependencies=[Depends(require_admin)])
def approve_staff(username: str, body: StaffApprove):
    """Duyệt tài khoản tự đăng ký: cho đăng nhập với quyền được chọn (mặc định nhân viên)."""
    repo = get_persistence().staff
    row = repo.get_by_username(username)
    if not row:
        raise HTTPException(404, "Không tìm thấy nhân viên")
    if not row.get("pending"):
        raise HTTPException(409, "Tài khoản này không ở trạng thái chờ duyệt")
    return repo.update(username, {"pending": False, "active": True, "role": body.role})


@router.delete("/staff/{username}", status_code=204, dependencies=[Depends(require_admin)])
def reject_staff(username: str):
    """Từ chối đăng ký: xoá tài khoản chờ duyệt. Tài khoản đã hoạt động thì dùng Khoá, không xoá (giữ lịch sử ai đã làm gì)."""
    if not get_persistence().staff.delete_pending(username):
        raise HTTPException(409, "Chỉ xoá được tài khoản đang chờ duyệt; tài khoản đang dùng hãy Khoá")


# ------------------------------------------------------------------ khách hàng / đơn hàng
SHIP_FREE_FROM = 1_000_000   # theo data/docs/giao-hang.md: đơn từ 1.000.000đ miễn phí giao hàng tiêu chuẩn
SHIP_FEE = 30_000


@router.get("/customers", response_model=list[CustomerOut])
def list_customers(limit: int = Query(200, ge=1, le=1000)):
    return get_persistence().customers.list(limit)


@router.get("/orders", response_model=list[Order])
def list_orders(limit: int = Query(200, ge=1, le=1000)):
    return get_persistence().orders.list(limit)


@router.post("/orders", response_model=Order, status_code=201)
def create_order(body: OrderCreate, staff: dict = Depends(current_staff)):
    """Nhân viên tạo đơn cho khách đã có tài khoản. Giá lấy từ danh mục sản phẩm, phí ship theo chính sách cửa hàng."""
    store = get_store()
    cust = store.customer_by_phone(body.customer_phone)
    if not cust:
        raise HTTPException(404, "Không có tài khoản khách hàng với số điện thoại này (khách cần đăng ký trước)")
    items = []
    for it in body.items:
        p = store.products.get(it.sku.strip().upper())
        if not p or not p.get("active", True):
            raise HTTPException(400, f"Không có sản phẩm mã {it.sku}" if not p else f"{p['name']} đã ngừng kinh doanh")
        items.append({"sku": p["sku"], "name": p["name"], "qty": it.qty, "unit_price": p["price"], "category": p["category"]})
    subtotal = sum(i["qty"] * i["unit_price"] for i in items)
    fee = 0 if subtotal >= SHIP_FREE_FROM else SHIP_FEE
    now = get_settings().now().isoformat(timespec="seconds")
    order = {
        "customer_id": cust["customer_id"], "status": "confirmed", "created_at": now, "items": items,
        "subtotal": subtotal, "shipping_fee": fee, "total": subtotal + fee, "payment_method": body.payment_method,
        "shipping_address": body.shipping_address.strip(), "carrier": None, "tracking_no": None, "delivered_at": None,
        "estimated_delivery": None, "refund_status": None, "created_by": staff["username"],
        "tracking_events": [{"time": now, "event": "Đơn hàng đã được xác nhận"}],
    }
    return get_persistence().orders.create(order)


@router.post("/orders/{order_id}/payment-received", response_model=Order)
def confirm_payment(order_id: str, staff: dict = Depends(current_staff)):
    """Nhân viên xác nhận đã nhận tiền chuyển khoản của đơn đặt trên web (sau đó mới chuyển sang đang giao được)."""
    p = get_persistence()
    order = p.orders.get(order_id.strip().upper())
    if not order:
        raise HTTPException(404, "Không tìm thấy đơn hàng")
    if order.get("payment_status") != "awaiting_payment":
        raise HTTPException(409, "Đơn này không chờ chuyển khoản")
    if order["status"] == "cancelled":
        raise HTTPException(409, "Đơn đã huỷ")
    now = get_settings().now().isoformat(timespec="seconds")
    how = "chuyển khoản" if order.get("payment_method") == "bank_transfer" else f"{order.get('payment_method')} (nhân viên đối soát)"
    # có điều kiện: IPN của cổng thanh toán có thể vừa ghi nhận cùng lúc
    updated = p.orders.update_if(order["order_id"], "payment_status", "awaiting_payment", {
        "payment_status": "paid", "paid_at": now, "payment_confirmed_by": staff["username"],
        "tracking_events": [*order.get("tracking_events", []), {"time": now, "event": f"Đã nhận thanh toán {how}"}]})
    if updated is None:
        raise HTTPException(409, "Đơn vừa được ghi nhận thanh toán")
    return updated


@router.patch("/orders/{order_id}", response_model=Order)
def update_order_status(order_id: str, body: OrderStatusUpdate, response: Response, staff: dict = Depends(current_staff)):
    """Cập nhật trạng thái đơn qua Action Gateway: kiểm tra luồng trạng thái, ghi nhật ký; nhân viên huỷ đơn đang giao cần
    quản trị viên duyệt (trả 202 kèm yêu cầu chờ duyệt); huỷ đơn đã trả trước tự yêu cầu hoàn tiền."""
    oid = order_id.upper()
    rec = actions.request("order.update_status", {"order_id": oid, "status": body.status, "carrier": body.carrier,
                                                  "tracking_no": body.tracking_no}, Actor.staff(staff))
    if rec["status"] == "blocked":
        failed = {c["name"]: c["detail"] for c in rec.get("checks") or [] if c.get("blocking", True) and not c.get("ok")}
        if "order_exists" in failed:
            raise HTTPException(404, "Không tìm thấy đơn hàng")
        raise HTTPException(400 if "carrier" in failed else 409, "; ".join(failed.values()))
    if rec["status"] == "failed":
        raise HTTPException(409, (rec.get("result") or {}).get("error") or "Không cập nhật được đơn")
    order = get_persistence().orders.get(oid)
    if rec["status"] == "pending_approval":
        response.status_code = 202
        return {**order, "pending_action": {"action_id": rec["action_id"], "reason": (rec.get("approval") or {}).get("reason")}}
    return order


# ------------------------------------------------------------------ sản phẩm
def _stock_ok(stock: dict[str, int] | None) -> None:
    if stock and any(v < 0 or v > 1_000_000 for v in stock.values()):
        raise HTTPException(422, "Tồn kho phải từ 0 đến 1.000.000")


@router.get("/products", response_model=list[ProductOut])
def list_products():
    """Toàn bộ danh mục, gồm cả sản phẩm ngừng bán."""
    return get_persistence().products.list(include_inactive=True)


@router.post("/products", response_model=ProductOut, status_code=201)
def create_product(body: ProductCreate, admin: dict = Depends(require_admin)):
    _stock_ok(body.stock)
    data = {**body.model_dump(), "sku": body.sku.strip().upper()}
    try:
        p = get_persistence().products.create(data, by=admin["username"])
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    get_store().invalidate_products()
    return p


@router.patch("/products/{sku}", response_model=ProductOut)
def update_product(sku: str, body: ProductUpdate, staff: dict = Depends(current_staff)):
    """Nhân viên cập nhật tồn kho; giá, thông tin và ngừng/mở bán chỉ quản trị viên. Bot thấy thay đổi ngay (cache danh mục
    và semantic cache đổi phiên bản)."""
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(422, "Không có thay đổi")
    if staff["role"] != "admin" and set(changes) - {"stock"}:
        raise HTTPException(403, "Nhân viên chỉ được cập nhật tồn kho; giá và thông tin sản phẩm do quản trị viên sửa")
    _stock_ok(changes.get("stock"))
    sku = sku.strip().upper()
    if "images" in changes:  # chỉ đổi thứ tự / bỏ bớt ảnh đã tải lên (ảnh đầu tiên là ảnh đại diện)
        cur = (get_persistence().products.get(sku) or {}).get("images") or []
        if len(set(changes["images"])) != len(changes["images"]) or not set(changes["images"]) <= set(cur):
            raise HTTPException(422, "Danh sách ảnh chỉ được gồm các ảnh đã tải lên của sản phẩm")
        for url in set(cur) - set(changes["images"]):
            media.delete(sku, url)
        credits = (get_persistence().products.get(sku) or {}).get("image_credits") or {}
        changes["image_credits"] = {u: c for u, c in credits.items() if u in changes["images"]}
    p = get_persistence().products.update(sku, changes, by=staff["username"])
    if not p:
        raise HTTPException(404, "Không có sản phẩm này")
    get_store().invalidate_products()
    return p


@router.post("/products/{sku}/images", response_model=ProductOut, status_code=201)
async def upload_product_image(sku: str, request: Request, admin: dict = Depends(require_admin)):
    """Tải một ảnh lên (thân request là nội dung file ảnh, Content-Type image/jpeg|png|webp). Ảnh thêm vào cuối danh sách."""
    sku = sku.strip().upper()
    repo = get_persistence().products
    p = await run_in_threadpool(repo.get, sku)
    if not p:
        raise HTTPException(404, "Không có sản phẩm này")
    if len(p.get("images") or []) >= media.MAX_IMAGES:
        raise HTTPException(409, f"Mỗi sản phẩm tối đa {media.MAX_IMAGES} ảnh")
    limit = get_settings().max_image_mb * 1024 * 1024
    if int(request.headers.get("content-length") or 0) > limit:
        raise HTTPException(413, f"Ảnh tối đa {get_settings().max_image_mb}MB")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise HTTPException(413, f"Ảnh tối đa {get_settings().max_image_mb}MB")
    try:
        url = await run_in_threadpool(media.save, sku, bytes(data))
    except media.ImageError as e:
        raise HTTPException(415 if "JPG" in str(e) else 422, str(e)) from None
    p = await run_in_threadpool(repo.update, sku, {"images": [*(p.get("images") or []), url]}, admin["username"])
    get_store().invalidate_products()
    return p
