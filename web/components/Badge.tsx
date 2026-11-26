// Badge trung tính: viền 1px, chữ nhỏ. Màu ngữ nghĩa CHỈ nằm ở chấm tròn nhỏ phía trước.
//   green = đã xong (resolved) · amber = chuyển nhân viên / đang xử lý · red = nguy cơ trễ SLA, lỗi
//   blue = trạng thái active · slate/violet/sky = trung tính
const dots = {
  slate: "bg-slate-400",
  blue: "bg-[var(--active)]",
  green: "bg-emerald-500",
  amber: "bg-amber-500",
  red: "bg-red-500",
  violet: "bg-slate-500",
  sky: "bg-slate-400",
} as const;

export type Tone = keyof typeof dots;

export function Badge({ children, tone = "slate", dot = false }: { children: React.ReactNode; tone?: Tone; dot?: boolean }) {
  const semantic = tone === "green" || tone === "amber" || tone === "red" || tone === "blue";
  return (
    <span className="inline-flex h-5 items-center gap-1.5 whitespace-nowrap rounded-[4px] border border-rule px-1.5 text-[11.5px] font-medium text-[var(--ink)]">
      {(semantic || dot) && (
        <span className="relative flex size-1.5 shrink-0">
          {dot && <span className={`absolute inline-flex size-full rounded-full opacity-50 animate-ping-slow ${dots[tone]}`} />}
          <span className={`relative inline-flex size-1.5 rounded-full ${dots[tone]}`} />
        </span>
      )}
      {children}
    </span>
  );
}

export const AGENT_LABEL: Record<string, { label: string; tone: Tone }> = {
  order: { label: "Order", tone: "slate" },
  product: { label: "Product", tone: "slate" },
  tech: { label: "Tech", tone: "slate" },
  refund: { label: "Refund", tone: "slate" },
  rag: { label: "RAG", tone: "slate" },
};
