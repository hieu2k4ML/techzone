"use client";

// Thành phần dùng chung cho các tab AI vận hành (theo token của dashboard: card, panel, num, Badge chấm màu).
import { Badge } from "@/components/Badge";
import { fmtTime, vnd } from "@/lib/api";
import type { ActionEvent, CfOption, Counterfactual } from "@/lib/ops";
import { EVENT_VI, ROLE_VI } from "@/lib/ops";

export function Toolbar({ title, hint, children }: { title: string; hint?: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-b border-rule px-4 py-3">
      <div className="min-w-0">
        <div className="text-[13px] font-semibold">{title}</div>
        {hint && <div className="mt-0.5 text-[12px] text-muted">{hint}</div>}
      </div>
      <div className="flex flex-wrap items-center gap-2">{children}</div>
    </div>
  );
}

export function Segmented<T extends string>({ value, onChange, options }: { value: T; onChange: (v: T) => void; options: { key: T; label: string }[] }) {
  return (
    <div className="flex rounded-[6px] border border-rule p-0.5 text-[12.5px]">
      {options.map((o) => (
        <button
          key={o.key}
          onClick={() => onChange(o.key)}
          className={`rounded-[4px] px-2.5 py-1 font-medium transition-colors ${o.key === value ? "bg-[var(--panel)] text-[var(--ink)]" : "text-muted hover:text-[var(--ink)]"}`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <div className="px-4 py-12 text-center text-[13px] text-muted">{children}</div>;
}

export function Dot({ ok }: { ok: boolean }) {
  return <span className={`mt-[6px] size-1.5 shrink-0 rounded-full ${ok ? "bg-emerald-500" : "bg-red-500"}`} />;
}

export function Checks({ checks }: { checks: { name: string; ok: boolean; detail: string; blocking?: boolean }[] }) {
  return (
    <ul className="space-y-1">
      {checks.map((c) => (
        <li key={c.name} className="flex gap-2 text-[12.5px]">
          {c.blocking === false && !c.ok ? <span className="mt-[6px] size-1.5 shrink-0 rounded-full bg-amber-500" /> : <Dot ok={c.ok} />}
          <span>
            <span className="num text-[11.5px] text-muted">{c.name}</span> <span>{c.detail}</span>
            {c.blocking === false && <span className="text-muted"> (không chặn)</span>}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function Timeline({ events }: { events: ActionEvent[] }) {
  return (
    <ol className="space-y-1.5 border-l border-rule pl-3">
      {events.map((e, i) => (
        <li key={i} className="relative text-[12.5px]">
          <span className="absolute -left-[15.5px] top-[6px] size-1.5 rounded-full bg-[var(--rule-strong)]" />
          <span className="font-medium">{EVENT_VI[e.event] ?? e.event}</span>
          <span className="text-muted"> · {e.by}</span>
          <span className="num text-[11px] text-muted"> · {fmtTime(e.at)}</span>
          {e.detail != null && e.detail !== "" && (
            <div className="text-[12px] text-muted">{typeof e.detail === "string" ? e.detail : JSON.stringify(e.detail)}</div>
          )}
        </li>
      ))}
    </ol>
  );
}

const POLICY: Record<string, { label: string; tone: "green" | "amber" | "red" | "slate" }> = {
  eligible: { label: "Hợp chính sách", tone: "green" },
  needs_review: { label: "Cần duyệt", tone: "amber" },
  not_eligible: { label: "Không hợp lệ", tone: "red" },
  "n/a": { label: "Không áp dụng", tone: "slate" },
};

/** Bảng so sánh phương án (Counterfactual): phương án đề xuất được đánh dấu, phương án trái chính sách mờ đi. */
export function CfTable({ data, chosen }: { data: { recommended: string | null; options: CfOption[] }; chosen?: string | null }) {
  const max = Math.max(1, ...data.options.map((o) => o.score));
  return (
    <div className="scroll-thin overflow-x-auto">
      <table className="w-full text-[12.5px]">
        <thead>
          <tr className="panel border-b border-rule text-left text-[11.5px] text-muted">
            {["Phương án", "Chính sách", "Khách nhận", "Thời gian", "Phê duyệt", "Điểm"].map((h) => (
              <th key={h} className="whitespace-nowrap px-2.5 py-1.5 font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.options.map((o) => {
            const p = POLICY[o.policy] ?? POLICY["n/a"];
            return (
              <tr key={o.key} className={`border-b border-rule last:border-0 ${o.feasible ? "" : "opacity-55"}`}>
                <td className="px-2.5 py-2 align-top">
                  <div className="font-medium">{o.title}</div>
                  <div className="mt-0.5 flex flex-wrap gap-1">
                    {o.key === data.recommended && <Badge tone="blue">Đề xuất</Badge>}
                    {chosen && o.key === chosen && <Badge tone="green">Khách chọn</Badge>}
                  </div>
                </td>
                <td className="px-2.5 py-2 align-top">
                  <Badge tone={p.tone}>{p.label}</Badge>
                </td>
                <td className="px-2.5 py-2 align-top">
                  {o.customer_gets}
                  {!!o.customer_loss && <div className="text-[11.5px] text-muted">Khách mất {vnd(o.customer_loss)}</div>}
                </td>
                <td className="num whitespace-nowrap px-2.5 py-2 align-top">{o.days[1] ? `${o.days[0]}–${o.days[1]} ngày` : "ngay"}</td>
                <td className="whitespace-nowrap px-2.5 py-2 align-top">{o.approval ? ROLE_VI[o.approval] : <span className="text-muted">tự động</span>}</td>
                <td className="px-2.5 py-2 align-top" title={o.score_parts ? JSON.stringify(o.score_parts) : undefined}>
                  <div className="flex items-center gap-2">
                    <div className="h-1.5 w-16 overflow-hidden rounded-full bg-[var(--panel)]">
                      <div className={`h-full rounded-full ${o.feasible ? "bg-[var(--active)]" : "bg-slate-400"}`} style={{ width: `${(o.score / max) * 100}%` }} />
                    </div>
                    <span className="num text-[11.5px]">{o.score}</span>
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function CfAssumptions({ cf }: { cf: Counterfactual }) {
  return (
    <ul className="mt-2 space-y-0.5 text-[11.5px] text-muted">
      {cf.assumptions.map((a) => (
        <li key={a}>· {a}</li>
      ))}
    </ul>
  );
}
