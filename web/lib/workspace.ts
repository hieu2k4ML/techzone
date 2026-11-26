// Tiện ích dùng chung cho màn Workspace: nhãn agent, mô tả bước tool, hạng thành viên, màu avatar.
import type { ConversationSummary, Order, TraceStep, TurnTrace } from "@/lib/types";

export const AGENTS: Record<string, { label: string; short: string }> = {
  triage: { label: "Triage Agent", short: "Triage" },
  order: { label: "Order Agent", short: "Order" },
  product: { label: "Product Agent", short: "Product" },
  tech: { label: "Technical Agent", short: "Technical" },
  refund: { label: "Refund Agent", short: "Refund" },
  rag: { label: "Knowledge Agent", short: "Knowledge" },
  guide: { label: "Web Guide Agent", short: "Guide" },
  case: { label: "Case Resolution Agent", short: "Case" },
  supervisor: { label: "Supervisor", short: "Supervisor" },
  cache: { label: "Semantic Cache", short: "Cache" },
};

export const agentLabel = (a: string) => AGENTS[a]?.label ?? `${a} agent`;

/** Mô tả ngắn một bước tool, dùng cho thanh "agent đang phối hợp" */
export function stepLabel(s: TraceStep): string {
  const i = s.input;
  const q = (v: unknown) => (v ? `“${String(v).slice(0, 32)}”` : "");
  switch (s.tool) {
    case "get_order":
      return `Đã kiểm tra đơn ${i.order_id ?? ""}`.trim();
    case "list_my_orders":
      return "Đã xem danh sách đơn";
    case "track_shipment":
      return `Đã tra hành trình ${i.order_id ?? ""}`.trim();
    case "search_products":
      return `Đã tìm sản phẩm ${q(i.query)}`.trim();
    case "get_product":
      return `Đã xem sản phẩm ${i.sku ?? ""}`.trim();
    case "check_inventory":
      return `Đã kiểm tồn kho ${i.sku ?? ""}`.trim();
    case "compare_products":
      return "Đã so sánh sản phẩm";
    case "search_knowledge":
      return "Đã đối chiếu chính sách";
    case "check_refund_eligibility":
      return "Đã kiểm tra điều kiện hoàn tiền";
    case "create_refund_request":
      return "Đã tạo yêu cầu hoàn tiền";
    case "search_kb":
      return "Đã tra hướng dẫn kỹ thuật";
    case "get_known_issues":
      return "Đã xem lỗi đã biết";
    case "create_support_ticket":
      return "Đã tạo phiếu kỹ thuật";
    case "supervisor.plan":
      return `Supervisor chọn: ${i.capabilities ?? ""}`;
    case "case.open":
      return "Mở ca xử lý";
    case "case.resume":
      return "Tiếp tục ca đang chờ khách";
    case "counterfactual.simulate":
      return "Đã so sánh các phương án";
    case "action.request":
      return `Yêu cầu thao tác ${i.action ?? ""} qua Action Gateway`;
    case "semantic_cache":
      return `Trả lời từ semantic cache (${i.mode ?? ""})`;
    case "search_guide":
      return "Đã tra hướng dẫn website";
    default:
      return s.tool;
  }
}

/** Chuỗi agent của một lượt: Triage → các agent đã chạy */
export function agentChain(t: TurnTrace): string[] {
  return ["triage", ...t.agents];
}

// Hạng TechZone Member theo chính sách (tổng chi tiêu/năm): Bạc 5tr, Vàng 20tr, Kim Cương 50tr
export function memberTier(spend: number): { label: string; tone: string } {
  if (spend >= 50_000_000) return { label: "Kim Cương", tone: "bg-sky-50 text-sky-700 ring-sky-200/70" };
  if (spend >= 20_000_000) return { label: "Vàng", tone: "bg-amber-50 text-amber-700 ring-amber-200/70" };
  if (spend >= 5_000_000) return { label: "Bạc", tone: "bg-slate-100 text-slate-700 ring-slate-200" };
  return { label: "Thành viên", tone: "bg-slate-50 text-slate-600 ring-slate-200" };
}

export function yearSpend(orders: Order[]): number {
  const since = Date.now() - 365 * 864e5;
  return orders
    .filter((o) => o.status !== "cancelled" && new Date(o.created_at).getTime() >= since)
    .reduce((a, o) => a + o.total, 0);
}

// Avatar chữ cái trên nền pastel dịu, cố định theo tên
const PASTELS = [
  "bg-blue-100 text-blue-700",
  "bg-emerald-100 text-emerald-700",
  "bg-amber-100 text-amber-800",
  "bg-rose-100 text-rose-700",
  "bg-violet-100 text-violet-700",
  "bg-cyan-100 text-cyan-800",
  "bg-orange-100 text-orange-700",
  "bg-lime-100 text-lime-800",
];
export function pastel(name: string) {
  return PASTELS[[...name].reduce((a, c) => a + c.charCodeAt(0), 0) % PASTELS.length];
}
export function initials(name: string) {
  const w = name.trim().split(/\s+/);
  return (w.length > 1 ? w[w.length - 2][0] + w[w.length - 1][0] : name.slice(0, 2)).toUpperCase();
}

export type Filter = "all" | "ai" | "human";

/** Tên hiển thị: khách chưa đăng nhập thì ghép kênh + 4 ký tự cuối mã hội thoại để phân biệt */
export function displayName(c: { customer_name: string | null; user_id: string; channel?: string }): string {
  if (c.customer_name) return c.customer_name;
  return `Khách ${c.user_id.startsWith("tg_") ? "Telegram" : "web"} #${c.user_id.slice(-4)}`;
}
export const needsHuman = (c: ConversationSummary) => c.mode === "staff" || c.escalated;

/** Nhãn trạng thái nhỏ cho một hội thoại trong danh sách */
export function statusChip(c: ConversationSummary): { label: string; tone: string } {
  if (c.mode === "staff" && !c.assigned_to) return { label: "Cần duyệt", tone: "bg-orange-50 text-orange-700 ring-orange-200/70" };
  if (c.mode === "staff") return { label: `${c.assigned_to} đang xử lý`, tone: "bg-emerald-50 text-emerald-700 ring-emerald-200/70" };
  if (c.escalated) return { label: "Cần người hỗ trợ", tone: "bg-orange-50 text-orange-700 ring-orange-200/70" };
  return { label: "AI đang xử lý", tone: "bg-blue-50 text-blue-700 ring-blue-200/70" };
}

export function relTime(iso: string): string {
  const d = new Date(iso);
  const mins = Math.floor((Date.now() - d.getTime()) / 60000);
  if (mins < 1) return "vừa xong";
  if (mins < 60) return `${mins} phút`;
  if (mins < 1440 && d.getDate() === new Date().getDate()) return d.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
  return d.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" });
}
