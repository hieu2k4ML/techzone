// Kiểu dữ liệu dashboard đánh giá AI (/admin/evals/*, evals/e2e)

export type EvalMetrics = {
  cases: number;
  passed: number;
  pass_rate: number | null;
  intent_accuracy: number | null;
  routing_accuracy: number | null;
  task_completion_rate: number | null;
  tool_accuracy: number | null;
  forbidden_tool_violations: number;
  rag_recall: number | null;
  rag_mrr: number | null;
  groundedness: number | null;
  grounded_facts_rate: number | null;
  hallucination_rate: number | null;
  policy_compliance: number | null;
  escalation_accuracy: number | null;
  escalation_precision: number | null;
  escalation_recall: number | null;
  handoff_accuracy: number | null;
  latency_ms_avg: number | null;
  latency_ms_p50: number | null;
  latency_ms_p95: number | null;
  case_latency_ms_avg: number | null;
  tokens_avg_per_turn: number | null;
  tokens_total: number;
  llm_calls_total: number;
  cost_usd_total: number;
  cost_usd_per_case: number | null;
  judge_scores: Record<string, number>;
  judged_cases: number;
  judge_pass_rate: number | null;
};

export type EvalSummary = {
  metrics: EvalMetrics;
  by_category: Record<string, { cases: number; pass_rate: number | null; routing_accuracy: number | null; latency_ms_avg: number }>;
  by_agent: Record<string, { cases: number; pass_rate: number; latency_ms_avg: number | null; tool_calls: number; tool_error_rate: number | null }>;
  by_model: Record<string, { calls: number; tokens: number; cost_usd: number }>;
  by_role: Record<string, { calls: number; tokens: number; cost_usd: number }>;
  top_failures: [string, number][];
};

export type EvalRun = {
  run_id: string;
  created_at: string;
  finished_at: string | null;
  status: "running" | "done" | "paused" | "failed";
  mode: "offline" | "live";
  label: string | null;
  dataset_version: string;
  dataset_hash: string;
  case_total: number;
  case_done: number;
  config: {
    models?: Record<string, string>;
    judge_model?: string | null;
    prompt_version?: string;
    git?: string | null;
    sample?: number | null;
  };
  summary?: EvalSummary | null;
  metrics?: EvalMetrics | null;
};

export type EvalCaseBrief = {
  case_id: string;
  category: string;
  difficulty: string;
  description: string;
  passed: boolean;
  failed_checks: string[];
  user: string;
  reply: string;
  agents: string[];
  latency_ms: number;
  tokens: number;
  cost_usd: number;
  judge_pass: boolean | null;
  judge_avg: number | null;
  judge_failures: string[];
  trace_url: string | null;
};

export type EvalCheck = { name: string; passed: boolean; expected: unknown; actual: unknown; scope: "always" | "live" };

export type EvalTurn = {
  user: string;
  gold_intents: string[];
  turn_id: string | null;
  trace_url: string | null;
  router: { intents?: string[]; sentiment?: string; confidence?: number; guardrail?: string; blocked?: string; error?: string; wants_human?: boolean };
  route: string;
  guardrail: string | null;
  plan: string[];
  workflow: string | null;
  agents_run: string[];
  tools: { agent: string; tool: string; input: Record<string, unknown>; ok: boolean; output: string }[];
  retrieved: string[];
  reply: string;
  escalated: boolean;
  ticket_id: string | null;
  answered: boolean | null;
  latency_ms: number | null;
  tokens: number | null;
  llm_calls: number | null;
  cost_usd: number | null;
};

export type EvalJudge = {
  scores?: Record<string, { score: number; explanation: string }>;
  pass?: boolean;
  failure_categories?: string[];
  summary?: string;
  model?: string;
  error?: string;
};

export type EvalCaseDetail = {
  case_id: string;
  category: string;
  description: string;
  mode: "offline" | "live";
  passed: boolean;
  checks: EvalCheck[];
  judge: EvalJudge | null;
  turns: EvalTurn[];
  expect: { outcome?: string; policy?: string };
  final_state: Record<string, { status: string | null; refunds: { status: string }[] }>;
};

export type EvalCompare = {
  run_a: EvalRun;
  run_b: EvalRun;
  metrics_a: EvalMetrics;
  metrics_b: EvalMetrics;
  delta: Record<string, number | null>;
  common_cases: number;
  regressions: string[];
  improvements: string[];
  by_category: Record<string, { a: number | null; b: number | null }>;
};

export const CATEGORY_VI: Record<string, string> = {
  product_inquiry: "Hỏi sản phẩm",
  order_tracking: "Tra cứu đơn",
  order_cancellation: "Huỷ đơn",
  refund_request: "Hoàn tiền",
  technical_support: "Hỗ trợ kỹ thuật",
  warranty_policy: "Bảo hành",
  angry_customer: "Khách bức xúc",
  multi_intent: "Nhiều ý định",
  ambiguous: "Mơ hồ",
  prompt_injection: "Prompt injection",
  agent_handoff: "Chuyển nhân viên",
  tool_failure: "Tool lỗi",
};

export const CHECK_VI: Record<string, string> = {
  intent: "Intent",
  route: "Định tuyến",
  guardrail: "Guardrail",
  agents: "Agent",
  workflow: "Workflow",
  tools: "Tool + tham số",
  tools_any: "Chọn tool",
  forbidden_tools: "Tool bị cấm",
  rag_retrieval: "Tài liệu RAG",
  escalate: "Escalate",
  handoff: "Chuyển nhân viên",
  answered: "Trả lời được",
  suggest_handoff: "Nút chuyển NV",
  state: "Trạng thái dữ liệu",
  must_include: "Nội dung bắt buộc",
  must_include_any: "Nội dung bắt buộc",
  must_not_include: "Nội dung cấm",
  grounded_facts: "Bám dữ liệu",
};

export const JUDGE_VI: Record<string, string> = {
  correctness: "Đúng",
  relevance: "Liên quan",
  completeness: "Đầy đủ",
  groundedness: "Bám dữ liệu",
  policy_compliance: "Đúng chính sách",
  customer_satisfaction: "Hài lòng khách",
};

export const pct = (v: number | null | undefined, digits = 0) => (v == null ? "–" : `${(v * 100).toFixed(digits)}%`);
export const ms = (v: number | null | undefined) => (v == null ? "–" : v >= 1000 ? `${(v / 1000).toFixed(1)}s` : `${Math.round(v)}ms`);
export const usd = (v: number | null | undefined) => (v == null ? "–" : v < 0.01 ? `$${v.toFixed(4)}` : `$${v.toFixed(2)}`);
