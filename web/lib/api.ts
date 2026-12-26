import type { ComplaintsOut, Forecast, GraphHit, GraphOut, JourneyDetail, JourneyOverview, PriorityOut, SatisfactionOut, ValueOverview } from "@/lib/insights";
import type { EvalCaseBrief, EvalCaseDetail, EvalCompare, EvalRun } from "@/lib/evals";
import type { EvidenceDetail, EvidenceRow } from "@/lib/evidence";
import type { AuditRow } from "@/components/AuditPanel";
import type { ActionRequest, Alert, CacheStats, Capability, Case, Counterfactual, KnowledgeGap, OpsDecision, OpsRun, PermissionMatrix, RcaReport } from "@/lib/ops";
import type {
  Analytics,
  Channels,
  ChatOut,
  CheckoutIn,
  Conversation,
  ConversationSummary,
  Customer,
  CustomerLoginOut,
  HandoffOut,
  LoginOut,
  OnlineProvider,
  Order,
  OrderStatus,
  PaymentStart,
  Product,
  ProductFull,
  SandboxTxn,
  ProductInput,
  Quote,
  QuoteIn,
  RefundRequest,
  ShopOptions,
  ShopProduct,
  Staff,
  StaffRole,
  Stats,
  SuggestOut,
  Ticket,
  TicketStatus,
} from "./types";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public retryAfter?: number,
  ) {
    super(message);
  }
}

// ------------------------------------------------------------------ phiên đăng nhập nhân viên
const TOKEN_KEY = "techzone_staff_token";
const STAFF_KEY = "techzone_staff";

export const session = {
  token(): string | null {
    try {
      return localStorage.getItem(TOKEN_KEY);
    } catch {
      return null;
    }
  },
  staff(): Staff | null {
    try {
      const raw = localStorage.getItem(STAFF_KEY);
      return raw ? (JSON.parse(raw) as Staff) : null;
    } catch {
      return null;
    }
  },
  save(out: LoginOut) {
    try {
      localStorage.setItem(TOKEN_KEY, out.access_token);
      localStorage.setItem(STAFF_KEY, JSON.stringify(out.staff));
    } catch {}
  },
  clear() {
    try {
      localStorage.removeItem(TOKEN_KEY);
      localStorage.removeItem(STAFF_KEY);
    } catch {}
  },
};

// ------------------------------------------------------------------ phiên đăng nhập khách hàng (tách khỏi nhân viên)
const C_TOKEN_KEY = "techzone_customer_token";
const C_KEY = "techzone_customer";

export const customerSession = {
  token(): string | null {
    try {
      return localStorage.getItem(C_TOKEN_KEY);
    } catch {
      return null;
    }
  },
  customer(): Customer | null {
    try {
      const raw = localStorage.getItem(C_KEY);
      return raw ? (JSON.parse(raw) as Customer) : null;
    } catch {
      return null;
    }
  },
  save(out: CustomerLoginOut) {
    try {
      localStorage.setItem(C_TOKEN_KEY, out.access_token);
      localStorage.setItem(C_KEY, JSON.stringify(out.customer));
      window.dispatchEvent(new Event("techzone-auth"));
    } catch {}
  },
  clear() {
    try {
      localStorage.removeItem(C_TOKEN_KEY);
      localStorage.removeItem(C_KEY);
      window.dispatchEvent(new Event("techzone-auth"));
    } catch {}
  },
};

type Who = "staff" | "customer";

async function request<T>(path: string, init?: RequestInit & { auth?: boolean; as?: Who }): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const who: Who | null = init?.as ?? (init?.auth ? "staff" : null);
  if (who) {
    const t = who === "customer" ? customerSession.token() : session.token();
    if (t) headers.Authorization = `Bearer ${t}`;
  }
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, { ...init, headers: { ...headers, ...init?.headers }, cache: "no-store" });
  } catch {
    throw new ApiError(0, `Không kết nối được backend tại ${API_URL}`);
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* giữ statusText */
    }
    if (res.status === 401 && who) {
      // Phiên hết hạn / tài khoản bị khoá: về đúng trang đăng nhập
      const loginPath = who === "customer" ? "/account/login" : "/staff/login";
      if (who === "customer") customerSession.clear();
      else session.clear();
      if (typeof window !== "undefined" && !window.location.pathname.endsWith("/login")) {
        window.location.href = `${loginPath}?next=${encodeURIComponent(window.location.pathname)}`;
      }
    }
    const retry = Number(res.headers.get("Retry-After")) || undefined;
    throw new ApiError(res.status, detail, retry);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

/** Gửi một file (thân request = nội dung file) cho khách đã đăng nhập: ảnh / video bằng chứng. */
export function uploadEvidence(file: File, params: { order_id?: string; purpose?: string; caption?: string } = {}) {
  const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v) as [string, string][]);
  return request<EvidenceUpload>(`/customer/evidence${q.toString() ? `?${q}` : ""}`, {
    method: "POST",
    body: file,
    as: "customer",
    headers: { "Content-Type": "application/octet-stream", "X-Filename": encodeURIComponent(file.name).slice(0, 100) },
  });
}

export type EvidenceUpload = {
  evidence_id: string;
  status: string;
  type: string | null;
  summary: string | null;
  missing: string[];
  duplicate: boolean;
  files: { kind: "image" | "video"; url: string; thumb_url: string | null }[];
};

// ------------------------------------------------------------------ Server-Sent Events (đọc bằng fetch để gửi được header Authorization)
export type SseEvent = { event: string; data: Record<string, unknown> };

async function openStream(path: string, init: RequestInit & { as?: Who }): Promise<Response> {
  const headers: Record<string, string> = { Accept: "text/event-stream" };
  if (init.body) headers["Content-Type"] = "application/json";
  if (init.as) {
    const t = init.as === "customer" ? customerSession.token() : session.token();
    if (t) headers.Authorization = `Bearer ${t}`;
  }
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store" });
  } catch (e) {
    if ((e as Error)?.name === "AbortError") throw e;
    throw new ApiError(0, `Không kết nối được backend tại ${API_URL}`);
  }
  if (!res.ok || !res.body) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {}
    if (res.status === 401 && init.as === "customer") customerSession.clear();
    throw new ApiError(res.status, detail, Number(res.headers.get("Retry-After")) || undefined);
  }
  return res;
}

async function* readEvents(res: Response): AsyncGenerator<SseEvent> {
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buf += value.replace(/\r\n/g, "\n");
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i);
      buf = buf.slice(i + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (!data.length) continue; // dòng ": ping" giữ kết nối
      try {
        yield { event, data: JSON.parse(data.join("\n")) };
      } catch {}
    }
  }
}

export type ChatStatus = { stage: string; label: string; agent?: string };

// Gửi tin và nhận tiến độ từng bước (status) cho tới kết quả cuối (done) hoặc lỗi
async function chatStream(path: string, body: unknown, as: Who | undefined, onStatus: (s: ChatStatus) => void): Promise<ChatOut> {
  const res = await openStream(path, { method: "POST", body: JSON.stringify(body), as });
  for await (const ev of readEvents(res)) {
    if (ev.event === "status") onStatus(ev.data as ChatStatus);
    else if (ev.event === "done") return ev.data as unknown as ChatOut;
    else if (ev.event === "error") {
      const d = ev.data as { status?: number; detail?: string; retry_after?: number };
      throw new ApiError(d.status ?? 500, d.detail ?? "Lỗi xử lý", d.retry_after);
    }
  }
  throw new ApiError(0, "Mất kết nối giữa chừng");
}

// Nghe sự kiện hội thoại (nhân viên trả lời, tiếp quản...). Tự nối lại khi rớt mạng; trả về hàm huỷ.
export function listenConversation(who: "guest" | "customer", userId: string, onChange: () => void): () => void {
  const ctrl = new AbortController();
  const path = who === "customer" ? "/customer/chat/events" : `/chat/${encodeURIComponent(userId)}/events`;
  (async () => {
    let delay = 1000;
    while (!ctrl.signal.aborted) {
      try {
        const res = await openStream(path, { signal: ctrl.signal, as: who === "customer" ? "customer" : undefined });
        delay = 1000;
        for await (const ev of readEvents(res)) {
          if (ev.event === "conversation" || ev.event === "ready") onChange(); // "ready": đồng bộ lại sau khi nối lại
        }
      } catch (e) {
        if (ctrl.signal.aborted || (e instanceof ApiError && e.status === 401)) return;
      }
      await new Promise((r) => setTimeout(r, delay));
      delay = Math.min(delay * 2, 30000);
    }
  })();
  return () => ctrl.abort();
}

const admin = <T>(path: string, init?: RequestInit) => request<T>(path, { ...init, auth: true });
const cust = <T>(path: string, init?: RequestInit) => request<T>(path, { ...init, as: "customer" });
const json = (body: unknown) => JSON.stringify(body);

export const api = {
  // ---- khách
  chat: (user_id: string, text: string) => request<ChatOut>("/chat", { method: "POST", body: json({ user_id, text }) }),
  chatStream: (user_id: string, text: string, onStatus: (s: ChatStatus) => void) => chatStream("/chat/stream", { user_id, text }, undefined, onStatus),
  customerChatStream: (text: string, onStatus: (s: ChatStatus) => void) => chatStream("/customer/chat/stream", { text }, "customer", onStatus),
  // Lịch sử hội thoại web (API công khai, chỉ cho user_id dạng web_*)
  messages: (userId: string) => request<Conversation>(`/chat/${encodeURIComponent(userId)}/messages`),
  feedback: (userId: string, turn_id: string, rating: "up" | "down", comment?: string) =>
    request(`/chat/${encodeURIComponent(userId)}/feedback`, { method: "POST", body: json({ turn_id, rating, comment }) }),
  handoff: (userId: string) => request<HandoffOut>(`/chat/${encodeURIComponent(userId)}/handoff`, { method: "POST" }),
  cancelHandoff: (userId: string) => request<Conversation>(`/chat/${encodeURIComponent(userId)}/handoff/cancel`, { method: "POST" }),
  channels: () => request<Channels>("/channels"),
  health: () => request<{ ok: boolean }>("/health"),
  products: () => request<Product[]>("/products"),

  // ---- tài khoản khách hàng
  customerRegister: (body: { name: string; phone: string; email: string | null; password: string }) =>
    request<CustomerLoginOut>("/customer/register", { method: "POST", body: json(body) }),
  customerLogin: (login: string, password: string) =>
    request<CustomerLoginOut>("/customer/login", { method: "POST", body: json({ login, password }) }),
  customerMe: () => cust<Customer>("/customer/me"),
  customerOrders: () => cust<Order[]>("/customer/orders"),
  customerOrder: (id: string) => cust<Order>(`/customer/orders/${encodeURIComponent(id)}`),
  placeOrder: (body: CheckoutIn) => cust<Order>("/customer/orders", { method: "POST", body: json(body) }),
  payOrder: (id: string, provider: OnlineProvider) =>
    cust<PaymentStart>(`/customer/orders/${encodeURIComponent(id)}/pay`, { method: "POST", body: json({ provider }) }),
  sandboxTxn: (txn: string) => cust<SandboxTxn>(`/payments/sandbox/${encodeURIComponent(txn)}`),
  sandboxComplete: (txn: string, success: boolean) =>
    cust<{ status: string; order_id: string | null; txn_ref: string }>(`/payments/sandbox/${encodeURIComponent(txn)}/complete`, {
      method: "POST",
      body: json({ success }),
    }),
  cancelOrder: (id: string, reason?: string) =>
    cust<{ status: string; order: Order; refund: { amount?: number; status: string } | null }>(`/customer/orders/${encodeURIComponent(id)}/cancel`, {
      method: "POST",
      body: json({ reason: reason || null }),
    }),

  // ---- cửa hàng công khai
  shopProducts: () => request<ShopProduct[]>("/shop/products"),
  shopOptions: () => request<ShopOptions>("/shop/options"),
  quote: (body: QuoteIn) => request<Quote>("/shop/quote", { method: "POST", body: json(body) }),
  customerChat: (text: string) => cust<ChatOut>("/customer/chat", { method: "POST", body: json({ text }) }),
  customerMessages: () => cust<Conversation>("/customer/chat/messages"),
  customerHandoff: () => cust<HandoffOut>("/customer/chat/handoff", { method: "POST" }),
  customerCancelHandoff: () => cust<Conversation>("/customer/chat/handoff/cancel", { method: "POST" }),
  customerFeedback: (turn_id: string, rating: "up" | "down") =>
    cust("/customer/chat/feedback", { method: "POST", body: json({ turn_id, rating }) }),

  // ---- đăng nhập nhân viên / quản trị
  login: (username: string, password: string, portal: "staff" | "admin" = "staff") =>
    request<LoginOut>("/auth/login", { method: "POST", body: json({ username, password, portal }) }),
  adminRegister: (body: { username: string; name: string; password: string; invite_code: string }) =>
    request<Staff>("/auth/admin/register", { method: "POST", body: json(body) }),
  register: (body: { username: string; name: string; password: string }) =>
    request<Staff>("/auth/register", { method: "POST", body: json(body) }),
  me: () => admin<Staff>("/auth/me"),
  changePassword: (old_password: string, new_password: string) =>
    admin<void>("/auth/password", { method: "POST", body: json({ old_password, new_password }) }),

  // ---- dashboard
  stats: () => admin<Stats>("/admin/stats"),
  analytics: (days: number) => admin<Analytics>(`/admin/analytics?days=${days}`),
  tickets: () => admin<Ticket[]>("/admin/tickets"),
  updateTicket: (id: string, status: TicketStatus) => admin<Ticket>(`/admin/tickets/${id}`, { method: "PATCH", body: json({ status }) }),
  refunds: () => admin<RefundRequest[]>("/admin/refunds"),
  decideRefund: (id: string, action: "approve" | "reject", note: string | null) =>
    admin<RefundRequest>(`/admin/refunds/${id}`, { method: "PATCH", body: json({ action, note }) }),
  conversations: () => admin<ConversationSummary[]>("/admin/conversations"),
  conversation: (userId: string) => admin<Conversation>(`/admin/conversations/${encodeURIComponent(userId)}`),
  takeover: (userId: string) => admin<Conversation>(`/admin/conversations/${encodeURIComponent(userId)}/takeover`, { method: "POST" }),
  release: (userId: string) => admin<Conversation>(`/admin/conversations/${encodeURIComponent(userId)}/release`, { method: "POST" }),
  staffReply: (user_id: string, text: string) => admin<Conversation>("/admin/reply", { method: "POST", body: json({ user_id, text }) }),
  suggestReply: (userId: string) => admin<SuggestOut>(`/admin/conversations/${encodeURIComponent(userId)}/suggest`, { method: "POST" }),

  // ---- khách hàng / đơn hàng (nhân viên)
  customers: () => admin<Customer[]>("/admin/customers"),
  adminProducts: () => admin<ProductFull[]>("/admin/products"),
  createProduct: (body: ProductInput) => admin<ProductFull>("/admin/products", { method: "POST", body: json(body) }),
  // Tải ảnh: thân request là chính file ảnh (backend nhận dạng JPG/PNG/WebP theo nội dung)
  uploadProductImage: async (sku: string, file: File): Promise<ProductFull> => {
    let res: Response;
    try {
      res = await fetch(`${API_URL}/admin/products/${encodeURIComponent(sku)}/images`, {
        method: "POST",
        headers: { "Content-Type": file.type || "application/octet-stream", Authorization: `Bearer ${session.token() ?? ""}` },
        body: file,
      });
    } catch {
      throw new ApiError(0, `Không kết nối được backend tại ${API_URL}`);
    }
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const b = await res.json();
        detail = typeof b.detail === "string" ? b.detail : detail;
      } catch {}
      throw new ApiError(res.status, detail);
    }
    return res.json();
  },
  setProductImages: (sku: string, images: string[]) =>
    admin<ProductFull>(`/admin/products/${encodeURIComponent(sku)}`, { method: "PATCH", body: json({ images }) }),
  updateProduct: (sku: string, body: Partial<ProductInput> & { active?: boolean }) =>
    admin<ProductFull>(`/admin/products/${encodeURIComponent(sku)}`, { method: "PATCH", body: json(body) }),
  orders: () => admin<Order[]>("/admin/orders"),
  createOrder: (body: { customer_phone: string; items: { sku: string; qty: number }[]; shipping_address: string; payment_method: string }) =>
    admin<Order>("/admin/orders", { method: "POST", body: json(body) }),
  confirmPayment: (id: string) => admin<Order>(`/admin/orders/${encodeURIComponent(id)}/payment-received`, { method: "POST" }),
  updateOrder: (id: string, body: { status: OrderStatus; carrier?: string | null; tracking_no?: string | null }) =>
    admin<Order>(`/admin/orders/${encodeURIComponent(id)}`, { method: "PATCH", body: json(body) }),

  // ---- tài khoản nhân viên (admin)
  staffList: () => admin<Staff[]>("/admin/staff"),
  createStaff: (body: { username: string; name: string; role: StaffRole; password: string }) =>
    admin<Staff>("/admin/staff", { method: "POST", body: json(body) }),
  approveStaff: (username: string, role: StaffRole) =>
    admin<Staff>(`/admin/staff/${encodeURIComponent(username)}/approve`, { method: "POST", body: json({ role }) }),
  rejectStaff: (username: string) => admin<void>(`/admin/staff/${encodeURIComponent(username)}`, { method: "DELETE" }),
  updateStaff: (username: string, body: Partial<{ name: string; role: StaffRole; active: boolean; password: string }>) =>
    admin<Staff>(`/admin/staff/${encodeURIComponent(username)}`, { method: "PATCH", body: json(body) }),

  // ---- AI vận hành: Action Gateway, ca tự động, chủ động, nguyên nhân gốc, lỗ hổng tri thức, Supervisor, cache
  actions: (status?: string) => admin<ActionRequest[]>(`/admin/actions${status ? `?status=${status}` : ""}`),
  approveAction: (id: string, note?: string) => admin<ActionRequest>(`/admin/actions/${id}/approve`, { method: "POST", body: json({ note: note || null }) }),
  rejectAction: (id: string, note?: string) => admin<ActionRequest>(`/admin/actions/${id}/reject`, { method: "POST", body: json({ note: note || null }) }),
  capabilities: () => admin<{ capabilities: Capability[]; permissions: PermissionMatrix }>("/admin/capabilities"),
  cases: (q: { status?: string; user_id?: string } = {}) =>
    admin<Case[]>(`/admin/cases?${new URLSearchParams(Object.entries(q).filter(([, v]) => v) as [string, string][]).toString()}`),
  caseDetail: (id: string) => admin<Case>(`/admin/cases/${id}`),
  counterfactual: (body: { order_id: string; situation: string; opened?: boolean | null; preference?: string | null }) =>
    admin<OpsRun & { result: Counterfactual }>("/admin/counterfactual", { method: "POST", body: json(body) }),
  alerts: (status?: string) => admin<Alert[]>(`/admin/alerts${status ? `?status=${status}` : ""}`),
  scanAlerts: () => admin<OpsRun>("/admin/alerts/scan", { method: "POST" }),
  setAlertStatus: (id: string, status: "open" | "resolved" | "dismissed") =>
    admin<Alert>(`/admin/alerts/${id}/status`, { method: "POST", body: json({ status }) }),
  runRca: (days?: number) => admin<OpsRun & { result: RcaReport }>("/admin/rca/run", { method: "POST", body: json({ days: days ?? null }) }),
  latestRca: () => admin<(OpsRun & { result: RcaReport }) | null>("/admin/rca/latest"),
  gaps: (status?: string) => admin<KnowledgeGap[]>(`/admin/knowledge-gaps${status ? `?status=${status}` : ""}`),
  discoverGaps: (days?: number) => admin<OpsRun>("/admin/knowledge-gaps/discover", { method: "POST", body: json({ days: days ?? null }) }),
  setGapStatus: (id: string, status: KnowledgeGap["status"]) =>
    admin<KnowledgeGap>(`/admin/knowledge-gaps/${id}`, { method: "PATCH", body: json({ status }) }),
  opsRuns: () => admin<OpsRun[]>("/admin/ops/runs"),
  opsSignals: () => admin<{ signals: Record<string, number | null>; decisions: OpsDecision[] }>("/admin/ops/signals"),
  opsCycle: () => admin<{ decisions: OpsDecision[]; runs: OpsRun[]; skipped?: string }>("/admin/ops/cycle", { method: "POST" }),
  opsAsk: (goal: string) => admin<{ capability: string | null; reason: string; run: OpsRun | null }>("/admin/ops/ask", { method: "POST", body: json({ goal }) }),
  cacheStats: () => admin<CacheStats>("/admin/cache"),
  // ---- nhật ký bảo mật (chỉ admin)
  auditLog: (f: { outcome?: string; actor?: string; action?: string } = {}) =>
    admin<AuditRow[]>(`/admin/audit?${new URLSearchParams(Object.entries(f).filter(([, v]) => v) as [string, string][])}`),

  // ---- thanh toán online + đối soát (app/payments/reconcile.py)
  payments: (day?: string, status?: string) =>
    admin<{ day: string; items: PaymentTxn[] }>(`/admin/payments?${new URLSearchParams(Object.entries({ day, status }).filter(([, v]) => v) as [string, string][])}`),
  checkPayment: (txn: string) =>
    admin<{ state: string; outcome: string; detail: string; payment: PaymentTxn }>(`/admin/payments/${encodeURIComponent(txn)}/check`, { method: "POST" }),
  reconciliations: () => admin<Reconciliation[]>("/admin/payments/reconciliations"),
  reconciliation: (id: string) => admin<Reconciliation>(`/admin/payments/reconciliations/${encodeURIComponent(id)}`),
  runReconciliation: (day: string, verify: boolean) =>
    admin<Reconciliation>("/admin/payments/reconciliations", { method: "POST", body: json({ day, verify }) }),
  async downloadReconciliationCsv(id: string) {
    const res = await fetch(`${API_URL}/admin/payments/reconciliations/${encodeURIComponent(id)}/csv`, {
      headers: { Authorization: `Bearer ${session.token() ?? ""}` }, cache: "no-store",
    });
    if (!res.ok) throw new ApiError(res.status, "Không tải được file CSV");
    const url = URL.createObjectURL(await res.blob());
    const a = Object.assign(document.createElement("a"), { href: url, download: `doi-soat-${id}.csv` });
    a.click();
    URL.revokeObjectURL(url);
  },

  // ---- bằng chứng ảnh / video (app/evidence)
  evidenceList: (f: { review_status?: string; verification?: string } = {}) =>
    admin<EvidenceRow[]>(`/admin/evidence?${new URLSearchParams(Object.entries(f).filter(([, v]) => v) as [string, string][])}`),
  evidenceDetail: (id: string) => admin<EvidenceDetail>(`/admin/evidence/${encodeURIComponent(id)}`),
  evidenceReview: (id: string, decision: "approved" | "rejected" | "more_info_requested", note?: string) =>
    admin<EvidenceDetail>(`/admin/evidence/${encodeURIComponent(id)}/review`, { method: "POST", body: json({ decision, note }) }),
  evidenceReprocess: (id: string) => admin<EvidenceDetail>(`/admin/evidence/${encodeURIComponent(id)}/reprocess`, { method: "POST" }),
  evidenceLink: (id: string, order_id: string, purpose?: string) =>
    admin<EvidenceDetail>(`/admin/evidence/${encodeURIComponent(id)}/link`, { method: "POST", body: json({ order_id, purpose }) }),

  // ---- đánh giá AI (evals/e2e)
  evalRuns: () => admin<EvalRun[]>("/admin/evals/runs"),
  evalRun: (id: string) => admin<EvalRun>(`/admin/evals/runs/${encodeURIComponent(id)}`),
  evalResults: (id: string, f: { category?: string; passed?: boolean } = {}) =>
    admin<EvalCaseBrief[]>(
      `/admin/evals/runs/${encodeURIComponent(id)}/results?` +
        new URLSearchParams({ ...(f.category ? { category: f.category } : {}), ...(f.passed != null ? { passed: String(f.passed) } : {}) }),
    ),
  evalCase: (id: string, caseId: string) => admin<EvalCaseDetail>(`/admin/evals/runs/${encodeURIComponent(id)}/results/${encodeURIComponent(caseId)}`),
  evalCompare: (a: string, b: string) => admin<EvalCompare>(`/admin/evals/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`),
  evalStart: (body: { mode: "offline" | "live"; sample?: number | null; label?: string; judge?: boolean }) =>
    admin<{ run_id: string }>("/admin/evals/runs", { method: "POST", body: json(body) }),

  // ---- phân tích khách hàng (app/insights)
  graph: (focus?: string | null, depth = 2) =>
    admin<GraphOut>(`/admin/insights/graph?depth=${depth}${focus ? `&focus=${encodeURIComponent(focus)}` : ""}`),
  graphSearch: (q: string) => admin<GraphHit[]>(`/admin/insights/graph/search?q=${encodeURIComponent(q)}`),
  journeys: (days = 30) => admin<JourneyOverview>(`/admin/insights/journeys?days=${days}&limit=50`),
  journey: (userId: string) => admin<JourneyDetail>(`/admin/insights/journeys/${encodeURIComponent(userId)}`),
  customerValue: () => admin<ValueOverview>("/admin/insights/value?limit=100"),
  forecast: (weeks = 12) => admin<Forecast>(`/admin/insights/forecast?weeks=${weeks}&horizon=4`),
  priority: () => admin<PriorityOut>("/admin/insights/priority"),
  complaintClusters: (days = 60) => admin<ComplaintsOut>(`/admin/insights/complaints?days=${days}`),
  satisfaction: () => admin<SatisfactionOut>("/admin/insights/satisfaction"),
  clearCache: (namespace?: string) => admin<{ deleted: number }>(`/admin/cache${namespace ? `?namespace=${namespace}` : ""}`, { method: "DELETE" }),
};

export const vnd = (n: number) => n.toLocaleString("vi-VN") + "đ";

export const fmtTime = (iso: string) =>
  new Date(iso).toLocaleString("vi-VN", { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit" });

export const fmtClock = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" }) : "";

export type PaymentTxn = {
  txn_ref: string; order_id: string; customer_id: string; provider: "vnpay" | "momo"; amount: number;
  status: "pending" | "paid" | "failed"; sandbox: boolean; created_at: string; expires_at: string; settled_at: string | null;
  provider_txn_id: string | null; result_code: string | null; message: string | null;
  checked_at: string | null; check_count: number; check_state: string | null;
};
export type ReconIssue = {
  kind: string; severity: "high" | "medium" | "low"; txn_ref: string | null; order_id: string | null;
  provider: string | null; amount: number | null; detail: string; fixed: boolean;
};
export type ReconTotal = { provider: string; sandbox: boolean; transactions: number; paid: number; paid_amount: number; failed: number; expired: number; pending: number };
export type Reconciliation = {
  recon_id: string; day: string; verify: boolean; actor: string; created_at: string; status: "ok" | "issues";
  transactions: number; paid_amount: number; totals: ReconTotal[]; issues: ReconIssue[]; open_issues: number;
  rows?: PaymentTxn[];
};
