// Khớp với app/schemas.py ở backend (xem http://localhost:8000/docs)

export type Role = "user" | "assistant" | "staff";
export type Mode = "bot" | "staff";

export interface ChatOut {
  reply: string;
  paused: boolean;
  assigned_to: string | null;
  turn_id: string | null;
  guardrail: "off_topic" | "prompt_injection" | null;
  suggest_handoff: boolean;
  intents: string[] | null;
  agents: string[];
  escalated: boolean;
  ticket_id: string | null;
  customer_id: string | null;
  cache_hit?: boolean;
  case_id?: string | null;
}

export interface Message {
  role: Role;
  content: string;
  ts?: string | null;
  turn_id?: string | null;
  staff_name?: string | null;
  suggest_handoff?: boolean | null;
  trace?: TurnTrace | null; // chỉ có ở API nhân viên
  kind?: "notification" | "update" | null; // tin chủ động / báo kết quả duyệt
  agents?: string[] | null; // API phía khách: agent đã trả lời
  escalated?: boolean | null;
  ticket_id?: string | null;
}

/** Vết xử lý một lượt bot trả lời */
export interface TurnTrace {
  intents: string[];
  agents: string[];
  confidence: number | null;
  latency_ms: number | null;
  tokens: number | null;
  llm_calls: number | null;
  escalated: boolean;
  failed: boolean;
  steps?: TraceStep[];
}

/** Một bước tool mà agent đã gọi trong lượt */
export interface TraceStep {
  agent: string;
  tool: string;
  input: Record<string, string | number | boolean>;
  ok: boolean;
  refs: { id?: string | null; source: string; url?: string | null }[];
}

export interface Conversation {
  user_id: string;
  customer_id: string | null;
  customer_name: string | null;
  mode: Mode;
  assigned_to: string | null;
  messages: Message[];
}

export type Channel = "web" | "telegram";

export interface ConversationSummary {
  user_id: string;
  channel: Channel;
  customer_id: string | null;
  customer_name: string | null;
  last_message: string | null;
  last_role: Role | null;
  message_count: number;
  escalated: boolean;
  mode: Mode;
  assigned_to: string | null;
  updated_at: string;
}

export type TicketStatus = "open" | "in_progress" | "resolved";

export interface Ticket {
  ticket_id: string;
  type: "human_handoff" | "tech_support";
  status: TicketStatus;
  customer_id: string | null;
  channel_user_id: string | null;
  created_at: string;
  reason: string | null;
  summary: string | null;
  priority?: string;
  draft_reply?: string | null;
  updated_by?: string | null;
}

export interface RefundRequest {
  request_id: string;
  order_id: string;
  customer_id: string | null;
  reason: string;
  opened: boolean;
  amount: number;
  decision: string;
  status: string;
  created_at: string;
  staff_note: string | null;
  decided_by?: string | null;
}

export interface Stats {
  open_tickets: number;
  pending_refunds: number;
  conversations: number;
  total_tickets: number;
  staff_mode_conversations: number;
  pending_staff: number;
  waiting_handoff: number;
  pending_approvals?: number;
  open_alerts?: number;
  open_cases?: number;
}

export interface HandoffOut {
  ticket_id: string | null;
  already: boolean;
  conversation: Conversation;
}

export interface Channels {
  web: boolean;
  telegram: boolean;
  telegram_username: string | null;
  telegram_mode: string;
}


// ---- nhân viên
export type StaffRole = "admin" | "agent";

export interface Staff {
  username: string;
  name: string;
  role: StaffRole;
  active: boolean;
  pending: boolean;
  created_at: string;
}

export interface LoginOut {
  access_token: string;
  token_type: string;
  expires_at: string;
  staff: Staff;
}

// ---- thống kê
export interface NamedCount {
  name: string;
  count: number;
}

export interface Analytics {
  days: number;
  totals: {
    turns: number;
    conversations: number;
    escalations: number;
    escalation_rate: number;
    failures: number;
    avg_latency_ms: number;
    p95_latency_ms: number;
    feedback_up: number;
    feedback_down: number;
    csat: number | null;
    cache_hits?: number;
    cache_hit_rate?: number;
    unanswered?: number;
  };
  daily: { date: string; turns: number; escalations: number }[];
  intents: NamedCount[];
  agents: NamedCount[];
  channels: NamedCount[];
  recent_negative: { turn_id: string; user_id: string; comment: string | null; created_at: string; intents: string[] }[];
}

// ---- khách hàng / đơn hàng
export interface Customer {
  customer_id: string;
  name: string;
  phone: string;
  email: string | null;
  created_at: string;
}

export interface CustomerLoginOut {
  access_token: string;
  token_type: string;
  expires_at: string;
  customer: Customer;
}

export type OrderStatus = "confirmed" | "shipping" | "delivered" | "cancelled";

export interface OrderItem {
  sku: string;
  name: string;
  qty: number;
  unit_price: number;
  category?: string;
}

export interface Order {
  order_id: string;
  customer_id: string;
  status: OrderStatus | string;
  created_at: string;
  items: OrderItem[];
  subtotal: number;
  shipping_fee: number;
  total: number;
  payment_method: string;
  shipping_address: string;
  carrier: string | null;
  tracking_no: string | null;
  delivered_at: string | null;
  estimated_delivery: string | null;
  tracking_events: { time: string; event: string }[];
  created_by?: string;
  // Đơn khách tự đặt trên web
  channel?: string;
  payment_status?: "cod" | "awaiting_payment" | "paid";
  delivery?: "standard" | "express";
  city?: string;
  recipient_name?: string;
  recipient_phone?: string;
  note?: string | null;
  bank?: BankInstructions; // chỉ có khi đơn đang chờ chuyển khoản
}

export interface BankInstructions {
  bank: string;
  account_no: string;
  account_name: string;
  amount: number;
  content: string;
}

// Cửa hàng công khai (/shop/*)
export interface ShopProduct {
  sku: string;
  name: string;
  category: ProductCategory;
  brand: string;
  price: number;
  specs: Record<string, string>;
  warranty_months: number | null;
  description: string;
  stock: Record<string, number>;
  in_stock: number;
  orderable: boolean;
  images: string[]; // đường dẫn /media/... (ảnh đầu tiên là ảnh đại diện)
}

export interface ShopOptions {
  cities: string[];
  warehouse_cities: string[];
  delivery: Record<"standard" | "express", string>;
  payment: Record<"COD" | "bank_transfer", string>;
  free_shipping_from: number;
  shipping_fee: number;
  express_fee: number;
  cod_max: number;
}

export interface Quote {
  lines: (OrderItem & { line_total: number })[];
  subtotal: number;
  shipping_fee: number;
  total: number;
  free_shipping_from: number;
  missing_for_free_shipping: number;
  city: string;
  delivery: "standard" | "express";
  payment_method: "COD" | "bank_transfer";
  estimated_delivery: string;
  eta_text: string;
  express_available: boolean;
  express_note: string | null;
  cod_available: boolean;
}

export type QuoteIn = {
  items: { sku: string; qty: number }[];
  city: string;
  delivery: "standard" | "express";
  payment_method: "COD" | "bank_transfer";
};

export type CheckoutIn = QuoteIn & {
  recipient_name: string;
  recipient_phone: string;
  address: string;
  note?: string | null;
  checkout_id: string;
};

export interface Product {
  sku: string;
  name: string;
  price: number;
  category: string;
}

export type ProductCategory = "phone" | "laptop" | "tablet" | "audio" | "watch" | "accessory" | "software" | "gift_card";

// Bản đầy đủ cho tab Sản phẩm (dashboard)
export interface ProductFull extends Product {
  category: ProductCategory;
  brand: string;
  specs: Record<string, string>;
  warranty_months: number;
  stock: Record<string, number>;
  description: string;
  active: boolean;
  images: string[];
  updated_at: string | null;
  updated_by: string | null;
}

export type ProductInput = Omit<ProductFull, "active" | "updated_at" | "updated_by" | "images">;

// AI gợi ý trả lời cho nhân viên (POST /admin/conversations/{id}/suggest)
export type SourceRef = { id: string; source: string; url?: string | null };
export type ReplySuggestion = { label: string; text: string; sources: SourceRef[] };
export type SuggestOut = {
  user_id: string;
  summary: string;
  next_action: string | null;
  suggestions: ReplySuggestion[];
  customer: { customer_id: string; name: string | null; orders: string[] } | null;
  documents: SourceRef[];
  based_on: number;
  generated_at: string;
};
