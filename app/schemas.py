"""Pydantic v2 models cho API (dùng chung với frontend qua OpenAPI tại /docs)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# web chat chỉ được dùng hội thoại web_*, không chạm được hội thoại Telegram. Mã hội thoại của khách vãng lai là "khoá" duy nhất
# để đọc hội thoại: tối thiểu 10 ký tự (frontend sinh 20 ký tự ngẫu nhiên) để không đoán / tự đặt được mã ngắn trùng người khác.
WEB_USER_ID = r"^web_[A-Za-z0-9_-]{10,60}$"
Mode = Literal["bot", "staff"]


# ------------------------------------------------------------------ chat
class ChatIn(BaseModel):
    user_id: str = Field(pattern=WEB_USER_ID, examples=["web_1001"])
    text: str = Field(min_length=1, max_length=2000)


class ChatOut(BaseModel):
    reply: str
    paused: bool = False                    # nhân viên đang tiếp quản: bot không trả lời, chờ nhân viên
    assigned_to: str | None = None
    turn_id: str | None = None              # dùng để gửi đánh giá 👍/👎
    guardrail: str | None = None            # off_topic | prompt_injection: bot trả câu cố định, không chạy agent
    suggest_handoff: bool = False           # bot chưa trả lời được: hiện nút "Chuyển nhân viên"
    intents: list[str] | None = None
    agents: list[str] = []
    escalated: bool = False
    ticket_id: str | None = None
    customer_id: str | None = None
    cache_hit: bool = False                 # trả lời từ semantic cache
    case_id: str | None = None              # ca xử lý tự động (Autonomous Case Resolution) của lượt này


class TraceStep(BaseModel):
    agent: str
    tool: str
    input: dict = {}
    ok: bool = True
    refs: list[dict] = []                   # tài liệu tham chiếu (search_knowledge, search_kb)


class TurnTrace(BaseModel):
    """Vết xử lý một lượt bot trả lời: router chọn intent nào, agent nào chạy, tốn bao lâu, bao nhiêu token."""
    intents: list[str] = []
    agents: list[str] = []
    confidence: float | None = None
    latency_ms: int | None = None
    tokens: int | None = None
    llm_calls: int | None = None
    escalated: bool = False
    failed: bool = False
    steps: list[TraceStep] = []
    trace_url: str | None = None            # trace Langfuse của lượt (khi bật tracing)


class Message(BaseModel):
    role: Literal["user", "assistant", "staff"]
    content: str
    ts: str | None = None
    turn_id: str | None = None
    staff_name: str | None = None
    suggest_handoff: bool | None = None     # bot chưa trả lời được: hiện nút "Chuyển nhân viên"
    trace: TurnTrace | None = None          # chỉ có ở API của nhân viên
    # Thông tin công khai cho khách (không có vết xử lý nội bộ): agent nào trả lời, có chuyển nhân viên / tạo phiếu không
    agents: list[str] | None = None
    escalated: bool | None = None
    ticket_id: str | None = None
    kind: str | None = None                 # "notification": tin chủ động (không phải câu trả lời cho câu hỏi của khách)


class Conversation(BaseModel):
    user_id: str
    customer_id: str | None = None
    customer_name: str | None = None
    mode: Mode = "bot"
    assigned_to: str | None = None
    escalated: bool = False                 # khách đã yêu cầu gặp nhân viên, chưa ai xử lý xong
    messages: list[Message]


class ConversationSummary(BaseModel):
    user_id: str
    channel: str
    customer_id: str | None = None
    customer_name: str | None = None
    last_message: str | None = None
    last_role: str | None = None
    message_count: int = 0
    escalated: bool = False
    mode: Mode = "bot"
    assigned_to: str | None = None
    updated_at: datetime


class HandoffOut(BaseModel):
    ticket_id: str | None
    already: bool = False                   # đã chuyển nhân viên trước đó (bấm lại không tạo phiếu mới)
    conversation: Conversation


class FeedbackIn(BaseModel):
    turn_id: str = Field(min_length=1, max_length=64)
    rating: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=500)


class FeedbackOut(BaseModel):
    turn_id: str
    rating: Literal["up", "down"]


# ------------------------------------------------------------------ phiếu / hoàn tiền
class Ticket(BaseModel):
    model_config = ConfigDict(extra="allow")
    ticket_id: str
    type: Literal["human_handoff", "tech_support", "exchange", "warranty"]
    status: Literal["open", "in_progress", "resolved"] = "open"
    customer_id: str | None = None
    channel_user_id: str | None = None
    created_at: str
    reason: str | None = None
    summary: str | None = None
    updated_by: str | None = None


class TicketUpdate(BaseModel):
    status: Literal["open", "in_progress", "resolved"]


class RefundRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    request_id: str
    order_id: str
    customer_id: str | None = None
    reason: str
    opened: bool
    amount: int
    decision: str
    status: str
    created_at: str
    staff_note: str | None = None
    decided_by: str | None = None


class RefundDecision(BaseModel):
    action: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=500)


class StaffReply(BaseModel):
    user_id: str
    text: str = Field(min_length=1, max_length=2000)


class SourceRef(BaseModel):
    id: str
    source: str
    url: str | None = None


class ReplySuggestion(BaseModel):
    label: str                              # "Trả lời thẳng" | "Đồng cảm" | "Hỏi thêm"
    text: str
    sources: list[SourceRef] = []           # đoạn tài liệu làm căn cứ (đã lọc: chỉ nguồn thật sự được đưa cho model)


class SuggestCustomer(BaseModel):
    customer_id: str
    name: str | None = None
    orders: list[str] = []


class SuggestOut(BaseModel):
    user_id: str
    summary: str                            # khách đang cần gì
    next_action: str | None = None          # việc nhân viên nên làm tiếp
    suggestions: list[ReplySuggestion]
    customer: SuggestCustomer | None = None
    documents: list[SourceRef] = []         # các đoạn tài liệu đã tra
    based_on: int                           # số tin trong hội thoại lúc soạn
    generated_at: str


class Stats(BaseModel):
    open_tickets: int
    pending_refunds: int
    conversations: int
    total_tickets: int
    staff_mode_conversations: int = 0
    pending_staff: int = 0                  # tài khoản tự đăng ký đang chờ duyệt
    waiting_handoff: int = 0                # khách bấm "Chuyển nhân viên", chưa có nhân viên nhận
    pending_approvals: int = 0              # thao tác chờ phê duyệt (Action Gateway)
    open_alerts: int = 0                    # cảnh báo chủ động đang mở
    open_cases: int = 0                     # ca xử lý tự động đang chờ khách / chờ duyệt


# ------------------------------------------------------------------ AI vận hành
class ActionDecision(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class NotificationIn(BaseModel):
    customer_id: str = Field(min_length=1, max_length=20)
    message: str = Field(min_length=10, max_length=1000)
    reason: str | None = Field(default=None, max_length=200)


class AlertStatusIn(BaseModel):
    status: Literal["open", "resolved", "dismissed"]
    note: str | None = Field(default=None, max_length=500)


class GapStatusIn(BaseModel):
    status: Literal["open", "accepted", "resolved", "dismissed"]
    note: str | None = Field(default=None, max_length=500)


class RunIn(BaseModel):
    days: int | None = Field(default=None, ge=1, le=90)


class CounterfactualIn(BaseModel):
    order_id: str = Field(min_length=3, max_length=20)
    situation: Literal["defective", "wrong_item", "damaged_in_shipping", "change_of_mind", "cancel_order"] = "defective"
    opened: bool | None = None
    preference: Literal["refund", "exchange", "repair"] | None = None


class AskIn(BaseModel):
    goal: str = Field(min_length=3, max_length=500)


# ------------------------------------------------------------------ nhân viên / đăng nhập
USERNAME = r"^[a-z0-9_.-]{3,32}$"


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=200)
    portal: Literal["staff", "admin"] = "staff"   # cổng quản trị chỉ cho tài khoản role=admin


class StaffOut(BaseModel):
    username: str
    name: str
    role: Literal["admin", "agent"]
    active: bool
    pending: bool = False                   # tự đăng ký, chờ quản trị viên duyệt
    created_at: datetime


class LoginOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    staff: StaffOut


class StaffCreate(BaseModel):
    username: str = Field(pattern=USERNAME, description="chữ thường, số, . _ -; 3-32 ký tự")
    name: str = Field(min_length=1, max_length=80)
    role: Literal["admin", "agent"] = "agent"
    password: str = Field(min_length=8, max_length=200)


class StaffRegister(BaseModel):
    username: str = Field(pattern=USERNAME, description="chữ thường, số, . _ -; 3-32 ký tự")
    name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=8, max_length=200)


class AdminRegister(StaffRegister):
    invite_code: str = Field(min_length=1, max_length=200)


class StaffApprove(BaseModel):
    role: Literal["admin", "agent"] = "agent"


class StaffUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    role: Literal["admin", "agent"] | None = None
    active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=200)


class PasswordChange(BaseModel):
    old_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)


# ------------------------------------------------------------------ khách hàng
PHONE = r"^(\+?84|0)\d{9,10}$"


class CustomerRegister(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    phone: str = Field(pattern=PHONE, description="Số điện thoại Việt Nam, ví dụ 0912345678")
    email: str | None = Field(default=None, max_length=120, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=200)


class CustomerLogin(BaseModel):
    login: str = Field(min_length=1, max_length=120, description="Số điện thoại hoặc email")
    password: str = Field(min_length=1, max_length=200)


class CustomerOut(BaseModel):
    customer_id: str
    name: str
    phone: str
    email: str | None = None
    created_at: datetime


class CustomerLoginOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    customer: CustomerOut


class CustomerChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


# ------------------------------------------------------------------ đơn hàng
OrderStatus = Literal["confirmed", "shipping", "delivered", "cancelled"]


class OrderItemIn(BaseModel):
    sku: str = Field(min_length=1, max_length=40)
    qty: int = Field(ge=1, le=20)


class OrderCreate(BaseModel):
    customer_phone: str = Field(pattern=PHONE, description="SĐT tài khoản khách đã đăng ký")
    items: list[OrderItemIn] = Field(min_length=1, max_length=20)
    shipping_address: str = Field(min_length=5, max_length=300)
    payment_method: Literal["COD", "bank_transfer", "card", "installment"] = "COD"


ShopCity = Literal["Hà Nội", "TP. Hồ Chí Minh", "Đà Nẵng", "Tỉnh thành khác"]


class QuoteIn(BaseModel):
    items: list[OrderItemIn] = Field(min_length=1, max_length=20)
    city: ShopCity
    delivery: Literal["standard", "express"] = "standard"
    payment_method: Literal["COD", "bank_transfer", "vnpay", "momo"] = "COD"


class CheckoutIn(QuoteIn):
    """Khách đã đăng nhập tự đặt hàng."""
    recipient_name: str = Field(min_length=2, max_length=80)
    recipient_phone: str = Field(pattern=PHONE)
    address: str = Field(min_length=10, max_length=300, description="Số nhà, đường, phường/xã, quận/huyện")
    note: str | None = Field(default=None, max_length=300)
    checkout_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$", description="Khoá chống tạo đơn trùng")


class PayIn(BaseModel):
    """Khách bấm thanh toán (lại) đơn đang chờ thanh toán online."""
    provider: Literal["vnpay", "momo"]


class SandboxCompleteIn(BaseModel):
    success: bool


class ReconcileIn(BaseModel):
    day: date                       # ngày (giờ Việt Nam) cần đối soát
    verify: bool = True             # hỏi lại cổng cả giao dịch đã ghi nhận (tốn 1 lượt truy vấn / giao dịch)


class CancelIn(BaseModel):
    reason: str | None = Field(default=None, max_length=200)


class OrderStatusUpdate(BaseModel):
    status: OrderStatus
    carrier: str | None = Field(default=None, max_length=40)
    tracking_no: str | None = Field(default=None, max_length=40)


class Order(BaseModel):
    model_config = ConfigDict(extra="allow")
    order_id: str
    customer_id: str
    status: str
    created_at: str
    items: list[dict]
    total: int


# ------------------------------------------------------------------ sản phẩm
ProductCategory = Literal["phone", "laptop", "tablet", "audio", "watch", "accessory", "software", "gift_card"]
Stock = dict[str, int]


class ProductBase(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    category: ProductCategory
    brand: str = Field(default="", max_length=60)
    price: int = Field(ge=0, le=1_000_000_000)
    specs: dict[str, str] = Field(default_factory=dict, max_length=30)
    warranty_months: int = Field(default=12, ge=0, le=120)
    stock: Stock = Field(default_factory=dict, max_length=20, description="Tồn kho theo thành phố")
    description: str = Field(default="", max_length=2000)


class ProductCreate(ProductBase):
    sku: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{1,39}$", examples=["PH-IP16-128"])


class ProductUpdate(BaseModel):
    """Nhân viên chỉ sửa được tồn kho; các trường còn lại (giá, tên, ngừng bán...) chỉ quản trị viên."""
    name: str | None = Field(default=None, min_length=2, max_length=120)
    category: ProductCategory | None = None
    brand: str | None = Field(default=None, max_length=60)
    price: int | None = Field(default=None, ge=0, le=1_000_000_000)
    specs: dict[str, str] | None = Field(default=None, max_length=30)
    warranty_months: int | None = Field(default=None, ge=0, le=120)
    stock: Stock | None = Field(default=None, max_length=20)
    description: str | None = Field(default=None, max_length=2000)
    active: bool | None = None
    images: list[str] | None = Field(default=None, max_length=8, description="Đổi thứ tự / bỏ bớt ảnh đã tải lên")


class ProductOut(ProductBase):
    sku: str
    active: bool = True
    images: list[str] = []
    image_credits: dict[str, dict] = {}     # url ảnh -> {title, author, license, license_url, source} (ảnh giấy phép mở)
    updated_at: str | None = None
    updated_by: str | None = None


# ------------------------------------------------------------------ thống kê
class NamedCount(BaseModel):
    name: str
    count: int


class DailyPoint(BaseModel):
    date: str
    turns: int
    escalations: int


class AnalyticsTotals(BaseModel):
    turns: int
    conversations: int
    escalations: int
    escalation_rate: float
    failures: int
    avg_latency_ms: int
    p95_latency_ms: int
    feedback_up: int
    feedback_down: int
    csat: float | None
    cache_hits: int = 0
    cache_hit_rate: float = 0.0
    unanswered: int = 0


class NegativeFeedback(BaseModel):
    turn_id: str
    user_id: str
    comment: str | None = None
    created_at: datetime
    intents: list[str] = []


class Analytics(BaseModel):
    days: int
    totals: AnalyticsTotals
    daily: list[DailyPoint]
    intents: list[NamedCount]
    agents: list[NamedCount]
    channels: list[NamedCount]
    recent_negative: list[NegativeFeedback]


# ------------------------------------------------------------------ khác
class DemoCustomer(BaseModel):
    user_id: str
    customer_id: str | None
    name: str
    note: str


class Channels(BaseModel):
    web: bool = True
    telegram: bool = False
    telegram_username: str | None = None
    telegram_mode: str = "off"


class Health(BaseModel):
    ok: bool
    rag_mode: str | None = None
    storage: str | None = None
    extra: dict[str, Any] = {}
