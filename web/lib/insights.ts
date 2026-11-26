// Kiểu dữ liệu cho nhóm "Phân tích khách hàng" (backend: app/insights, API /admin/insights/*)

export type NodeType = "customer" | "order" | "product" | "complaint" | "transaction" | "conversation";

export type GraphNode = {
  id: string;
  type: NodeType;
  label: string;
  depth: number;
  degree: number;
  status?: string | null;
  total?: number;
  amount?: number;
  orders?: number;
  revenue?: number;
  complaints?: number;
  complaint_rate?: number | null;
  created_at?: string;
  kind?: string | null;
  [k: string]: unknown;
};
export type GraphEdge = { source: string; target: string; rel: string; qty?: number; amount?: number };
export type GraphOverview = {
  nodes: number;
  edges: number;
  node_types: Record<NodeType, number>;
  relations: Record<string, number>;
  risky_products: { id: string; label: string; orders: number; complaints: number; complaint_rate: number | null }[];
  top_customers: { id: string; label: string; orders: number; revenue: number; complaints: number }[];
  co_complained_products: { a: string; b: string; customers: number }[];
};
export type GraphOut = { overview: GraphOverview; focus: string | null; nodes: GraphNode[]; edges: GraphEdge[]; truncated: boolean };
export type GraphHit = { id: string; type: NodeType; label: string; degree: number };

export type JourneyStatus = "escalating" | "cooling" | "stable" | "resolved";
export type JourneyRow = {
  user_id: string;
  customer_id: string | null;
  customer_name: string | null;
  turns: number;
  sessions: number;
  path: string[];
  shift_count: number;
  escalations: number;
  sentiment_start: string | null;
  sentiment_end: string | null;
  sentiment_trend: number;
  status: JourneyStatus;
  current_intent: string | null;
  last_at: string | null;
};
export type JourneyOverview = {
  days: number;
  conversations: number;
  status: Partial<Record<JourneyStatus, number>>;
  transitions: { from: string; to: string; count: number; kind: ShiftKind }[];
  intents: string[];
  top_paths: { path: string; count: number }[];
  escalation_by_start: { intent: string; conversations: number; escalated: number; rate: number }[];
  avg_turns_to_escalation: number | null;
  conversations_list: JourneyRow[];
  labels: Record<string, string>;
};
export type ShiftKind = "escalation" | "de_escalation" | "topic_change";
export type JourneyTurn = {
  turn_id: string;
  at: string | null;
  session: number;
  intents: string[];
  primary: string | null;
  sentiment: string | null;
  urgency: string | null;
  question: string;
  escalated: boolean;
  answered: boolean | null;
  feedback: "up" | "down" | null;
  shift: { from: string; to: string; kind: ShiftKind } | null;
};
export type JourneyDetail = JourneyRow & { timeline: JourneyTurn[]; shifts: { at: string; from: string; to: string; kind: ShiftKind }[] };

export type Segment = "vip" | "loyal" | "new" | "at_risk" | "dormant" | "prospect";
export type CustomerValue = {
  customer_id: string;
  name: string;
  orders: number;
  revenue: number;
  refunded: number;
  aov: number;
  recency_days: number | null;
  tenure_days: number | null;
  frequency_per_year: number;
  p_alive: number | null;
  churn_risk: number;
  risk_signals: number;
  predicted_value: number;
  clv: number;
  segment: Segment;
  segment_label: string;
  value_percentile: number;
  rfm: { r: number; f: number; m: number } | null;
  open_complaints: number;
  journey_status: JourneyStatus | null;
};
export type ValueOverview = {
  horizon_days: number;
  totals: { customers: number; buyers: number; revenue: number; predicted_value: number; clv: number; at_risk_customers: number; at_risk_predicted_value: number };
  segments: { segment: Segment; label: string; customers: number; clv: number; revenue: number }[];
  customers: CustomerValue[];
  method: string;
};

export type MetricForecast = {
  actual: number[];
  fitted: number[];
  forecast: number[];
  lower: number[];
  upper: number[];
  trend: number;
  rmse?: number;
  last_4w: number;
  prev_4w: number;
  change_4w: number | null;
  direction: "up" | "down" | "flat";
};
export type Forecast = {
  weeks: string[];
  future_weeks: string[];
  metrics: Record<string, MetricForecast>;
  history_weeks: number;
  min_weeks: number;
  reliable: boolean;
};

export type SatFactor = { feature: string; label: string; value: number; effect: number };
export type PriorityItem = {
  id: string;
  kind: "ticket" | "refund" | "action" | "case" | "alert";
  subtype: string | null;
  title: string;
  customer_id: string | null;
  customer_name: string | null;
  user_id: string | null;
  segment: string | null;
  clv: number | null;
  amount: number;
  opened_at: string;
  waiting_hours: number;
  sla_hours: number;
  sla_breached: boolean;
  sentiment: string | null;
  journey_status: JourneyStatus | null;
  score: number;
  tier: "P1" | "P2" | "P3";
  factors: Record<string, number>;
  reasons: string[];
  satisfaction: { probability: number; if_delayed_24h: number; factors: SatFactor[] };
  recommendation: string;
};
export type PriorityOut = {
  items: PriorityItem[];
  total: number;
  tiers: Record<"P1" | "P2" | "P3", number>;
  weights: Record<string, number>;
  factor_labels: Record<string, string>;
  breached: number;
};

export type ClusterStatus = "new" | "rising" | "stable" | "declining";
export type ComplaintCluster = {
  id: string;
  label: string[];
  size: number;
  customers: number;
  recent: number;
  baseline: number;
  expected: number;
  z: number;
  status: ClusterStatus;
  first_seen: string;
  last_seen: string;
  examples: { text: string; source: string; id: string; at: string }[];
  products: { name: string; count: number }[];
  intents: Record<string, number>;
  sources: Record<string, number>;
  daily: number[];
};
export type ComplaintsOut = {
  days: number;
  documents: number;
  recent_days: number;
  baseline_days: number;
  start?: string;
  status_count?: Partial<Record<ClusterStatus, number>>;
  clusters: ComplaintCluster[];
  emerging_terms: { term: string; recent: number; baseline: number; z: number; status: ClusterStatus }[];
};

export type SatisfactionOut = {
  samples: number;
  sources: Record<string, number>;
  mode: "prior" | "learned";
  evaluation: { folds: number; samples: number; brier: number; brier_baseline: number; brier_prior_only: number; auc: number | null; positive_rate: number } | null;
  weights: { feature: string; label: string; prior: number; weight: number; shift: number }[];
  calibration: { range: string; n: number; predicted: number | null; actual: number | null }[];
  feedback_total: number;
  csat_actual: number | null;
};

// ---- nhãn tiếng Việt dùng chung
export const NODE_META: Record<NodeType, { label: string; letter: string; color: string }> = {
  customer: { label: "Khách hàng", letter: "K", color: "var(--viz-1)" },
  order: { label: "Đơn hàng", letter: "Đ", color: "var(--viz-2)" },
  product: { label: "Sản phẩm", letter: "S", color: "var(--viz-3)" },
  complaint: { label: "Khiếu nại", letter: "!", color: "var(--viz-4)" },
  transaction: { label: "Giao dịch", letter: "₫", color: "var(--viz-5)" },
  conversation: { label: "Hội thoại", letter: "C", color: "var(--viz-6)" },
};
export const REL_VI: Record<string, string> = {
  PLACED: "đặt", CONTAINS: "gồm", FILED: "khiếu nại", ABOUT: "về", PAYS: "thanh toán", REFUNDS: "hoàn tiền", AFFECTS: "tác động",
  CHATTED: "chat", ESCALATED_TO: "chuyển thành", SETTLED_BY: "giải quyết bằng",
};
export const JOURNEY_STATUS: Record<JourneyStatus, { label: string; tone: "red" | "amber" | "green" | "slate" }> = {
  escalating: { label: "Đang leo thang", tone: "red" },
  cooling: { label: "Đang dịu", tone: "amber" },
  stable: { label: "Ổn định", tone: "slate" },
  resolved: { label: "Đã ổn", tone: "green" },
};
export const SHIFT_VI: Record<ShiftKind, string> = { escalation: "Leo thang", de_escalation: "Hạ nhiệt", topic_change: "Đổi chủ đề" };
export const SENTIMENT_VI: Record<string, string> = { positive: "Tích cực", neutral: "Bình thường", negative: "Không vui", angry: "Bực tức" };
export const CLUSTER_STATUS: Record<ClusterStatus, { label: string; tone: "red" | "amber" | "slate" | "green" }> = {
  rising: { label: "Đang tăng", tone: "red" },
  new: { label: "Mới xuất hiện", tone: "amber" },
  stable: { label: "Ổn định", tone: "slate" },
  declining: { label: "Đang giảm", tone: "green" },
};
export const METRIC_VI: Record<string, { label: string; money?: boolean; badWhenUp?: boolean }> = {
  revenue: { label: "Doanh thu", money: true },
  orders: { label: "Số đơn" },
  conversations: { label: "Hội thoại" },
  complaints: { label: "Khiếu nại / sự cố", badWhenUp: true },
  negative_feedback: { label: "Đánh giá 👎", badWhenUp: true },
};
export const pct = (x: number | null | undefined, d = 0) => (x == null ? "–" : `${(x * 100).toFixed(d)}%`);
export const shortVnd = (n: number) =>
  n >= 1e9 ? `${(n / 1e9).toFixed(1)} tỷ` : n >= 1e6 ? `${(n / 1e6).toFixed(n >= 1e8 ? 0 : 1)} tr` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : `${n}`;
