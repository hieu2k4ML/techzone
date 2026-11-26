// Kiểu dữ liệu + nhãn tiếng Việt cho AI vận hành: Action Gateway, ca tự động, counterfactual, chủ động, nguyên nhân gốc,
// lỗ hổng tri thức, Supervisor vận hành, semantic cache.
import type { Tone } from "@/components/Badge";

export type ActionStatus = "denied" | "blocked" | "pending_approval" | "executing" | "executed" | "failed" | "rejected" | "cancelled";

export interface ActionCheck {
  name: string;
  ok: boolean;
  detail: string;
  blocking: boolean;
}

export interface ActionEvent {
  at: string;
  event: string;
  by: string;
  detail: unknown;
}

export interface ActionRequest {
  action_id: string;
  action: string;
  title: string;
  summary: string;
  status: ActionStatus;
  params: Record<string, unknown>;
  facts: Record<string, unknown>;
  checks: ActionCheck[];
  approval: { mode: "auto" | "required"; role: "agent" | "admin" | null; reason: string } | null;
  risk: "low" | "medium" | "high";
  requested_by: { kind: "bot" | "staff" | "system"; id: string; role?: string; customer_id?: string; verification?: string };
  customer_id?: string | null;
  order_id?: string | null;
  links?: Record<string, string | null>;
  result?: Record<string, unknown> | null;
  note?: string | null;
  staff_note?: string | null;
  decided_by?: string | null;
  created_at: string;
  history: ActionEvent[];
}

export interface PermissionMatrix {
  thresholds: { auto_refund_max_vnd: number; admin_approval_above_vnd: number; notification_daily_limit: number };
  actions: { action: string; title: string; description: string; requesters: string[]; bot: string; staff: string; system: string; approval: string }[];
  rules: string[];
}

export interface Capability {
  key: string;
  name: string;
  kind: "agent" | "workflow";
  scope: string;
  uses_llm: boolean | "optional";
  actions: string[];
  description: string;
  trigger: string;
}

export interface CfOption {
  key: string;
  title: string;
  feasible: boolean;
  policy: string;
  customer_gets: string;
  refund_amount: number | null;
  customer_loss?: number;
  days: [number, number];
  approval: "agent" | "admin" | null;
  risk: "low" | "medium" | "high";
  score: number;
  score_parts?: Record<string, number>;
  notes: string[];
}

export interface Counterfactual {
  order_id: string;
  situation: string;
  recommended: string | null;
  options: CfOption[];
  facts: Record<string, unknown>;
  assumptions: string[];
}

export interface Case {
  case_id: string;
  type: string;
  status: "awaiting_customer" | "awaiting_approval" | "resolved" | "closed" | "blocked";
  user_id: string | null;
  customer_id: string | null;
  order_id: string | null;
  channel: string;
  reason?: string | null;
  proposed?: string | null;
  chosen?: string | null;
  outcome?: string | null;
  analysis?: { recommended: string | null; options: CfOption[] } | null;
  actions: { action_id: string; action: string; status: ActionStatus }[];
  timeline: { at: string; event: string; detail: unknown }[];
  created_at: string;
  updated_at?: string;
  action_records?: ActionRequest[];
}

export interface Alert {
  alert_id: string;
  rule: string;
  key: string;
  severity: "low" | "medium" | "high";
  status: "open" | "notified" | "resolved" | "dismissed";
  title: string;
  customer_id?: string | null;
  order_id?: string | null;
  user_id?: string | null;
  detail?: Record<string, unknown>;
  note?: string;
  customer_facing: boolean;
  suggested_message?: string | null;
  action_id?: string | null;
  action_status?: string | null;
  created_at: string;
  last_seen_at?: string;
  mentioned_in_chat?: string | boolean;
}

export interface RcaCause {
  category: string;
  key: string;
  title: string;
  count: number;
  customers: number;
  previous: number;
  growth: number | null;
  is_new?: boolean;
  score: number;
  confidence: "high" | "medium" | "low";
  hypothesis: string;
  recommendations: string[];
  evidence: { kind: string; id: string; order_id?: string | null; at: string }[];
}

export interface RcaReport {
  generated_at: string;
  window_days: number;
  events: number;
  previous_events: number;
  by_kind: Record<string, number>;
  causes: RcaCause[];
  summary: string;
  summary_source: "llm" | "template";
}

export interface OpsRun {
  run_id: string;
  capability: string;
  trigger: "schedule" | "manual" | string;
  reason: string;
  by: string;
  status: "running" | "done" | "failed";
  started_at: string;
  finished_at?: string;
  summary?: string;
  error?: string;
  params?: Record<string, unknown>;
  result?: unknown;
}

export interface OpsDecision {
  capability: string;
  run: boolean;
  reason: string;
}

export interface KnowledgeGap {
  gap_id: string;
  title: string;
  count: number;
  status: "open" | "accepted" | "resolved" | "dismissed";
  examples: { question: string; turn_id: string; signals: string[]; at: string }[];
  signals: Record<string, number>;
  intents: string[];
  coverage: number;
  missing_terms: string[];
  nearest_source: string | null;
  suggestion: string;
  first_seen: string;
  last_seen: string;
}

export interface CacheStats {
  enabled: boolean;
  store: string;
  embedding: boolean;
  namespaces: Record<string, { title: string; version: string; entries: number; hits: number; with_embedding: number }>;
  turns_7d: number;
  hits_7d: number;
  hit_rate_7d: number;
  top: { id: number; namespace: string; question: string; answer: string; hits: number; created_at: string; last_hit_at: string | null }[];
}

// ------------------------------------------------------------------ nhãn
export const ACTION_STATUS: Record<ActionStatus, { label: string; tone: Tone }> = {
  pending_approval: { label: "Chờ duyệt", tone: "amber" },
  executed: { label: "Đã thực hiện", tone: "green" },
  executing: { label: "Đang thực hiện", tone: "blue" },
  blocked: { label: "Bị chặn", tone: "red" },
  denied: { label: "Không có quyền", tone: "red" },
  failed: { label: "Lỗi", tone: "red" },
  rejected: { label: "Từ chối", tone: "slate" },
  cancelled: { label: "Đã huỷ", tone: "slate" },
};

export const ACTOR = { bot: "AI agent", staff: "Nhân viên", system: "Hệ thống" } as const;
export const ROLE_VI = { agent: "nhân viên", admin: "quản trị viên" } as const;
export const RISK: Record<string, { label: string; tone: Tone }> = {
  low: { label: "Rủi ro thấp", tone: "slate" },
  medium: { label: "Rủi ro vừa", tone: "amber" },
  high: { label: "Rủi ro cao", tone: "red" },
};

export const CASE_TYPE: Record<string, string> = {
  refund: "Hoàn tiền / trả hàng",
  exchange: "Đổi sản phẩm",
  warranty_claim: "Bảo hành",
  cancel_order: "Huỷ đơn",
  change_address: "Đổi địa chỉ giao",
};

export const CASE_STATUS: Record<string, { label: string; tone: Tone }> = {
  awaiting_customer: { label: "Chờ khách phản hồi", tone: "blue" },
  awaiting_approval: { label: "Chờ phê duyệt", tone: "amber" },
  resolved: { label: "Đã giải quyết", tone: "green" },
  closed: { label: "Đã đóng", tone: "slate" },
  blocked: { label: "Bị chặn", tone: "red" },
};

export const ALERT_RULE: Record<string, string> = {
  late_delivery: "Giao trễ",
  stuck_order: "Đơn treo",
  known_issue: "Lỗi đã biết",
  refund_sla: "SLA hoàn tiền",
  approval_sla: "SLA phê duyệt",
  waiting_staff: "Khách chờ nhân viên",
  repeat_complaints: "Khiếu nại lặp lại",
};

export const SEVERITY: Record<string, { label: string; tone: Tone }> = {
  high: { label: "Cao", tone: "red" },
  medium: { label: "Vừa", tone: "amber" },
  low: { label: "Thấp", tone: "slate" },
};

export const CAPABILITY_VI: Record<string, string> = {
  proactive_support: "Proactive Customer Support",
  root_cause: "Root Cause Analysis",
  knowledge_gaps: "Knowledge Gap Discovery",
  counterfactual: "Counterfactual Analysis",
  case_resolution: "Autonomous Case Resolution",
};

export const RCA_CATEGORY: Record<string, string> = {
  product_defect: "Sản phẩm",
  logistics: "Vận chuyển",
  bot_failure: "Hệ thống AI",
  knowledge: "Tri thức",
  policy_friction: "Chính sách",
  human_demand: "Cần người thật",
};

export const EVENT_VI: Record<string, string> = {
  requested: "Yêu cầu",
  checked: "Kiểm tra điều kiện",
  auto_approved: "Tự động duyệt",
  approval_required: "Cần phê duyệt",
  approve_clicked: "Nhân viên bấm duyệt",
  rechecked: "Kiểm tra lại điều kiện",
  approved: "Đã duyệt",
  rejected: "Từ chối",
  executed: "Thực hiện xong",
  failed: "Lỗi khi thực hiện",
  blocked: "Bị chặn",
  denied: "Không có quyền",
  cancelled: "Huỷ",
};
