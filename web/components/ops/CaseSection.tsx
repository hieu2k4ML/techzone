"use client";

import { useCallback, useEffect, useState } from "react";
import { useToast } from "@/components/ui";
import { api, ApiError, vnd } from "@/lib/api";
import type { ActionRequest, Case } from "@/lib/ops";
import { ACTION_STATUS, CASE_STATUS, CASE_TYPE, ROLE_VI } from "@/lib/ops";

// Phần "Ca xử lý & phê duyệt" trong cột phải Workspace: ca mới nhất của hội thoại, các phương án đã so sánh,
// và thao tác chờ duyệt (nhân viên duyệt ngay tại đây, vẫn qua Action Gateway).

const TONE_CLS: Record<string, string> = {
  blue: "bg-blue-50 text-blue-700 ring-blue-200/70",
  amber: "bg-amber-50 text-amber-700 ring-amber-200/70",
  green: "bg-emerald-50 text-emerald-700 ring-emerald-200/70",
  red: "bg-rose-50 text-rose-700 ring-rose-200/70",
  slate: "bg-slate-100 text-slate-600 ring-slate-200",
  violet: "bg-violet-50 text-violet-700 ring-violet-200/70",
  sky: "bg-sky-50 text-sky-700 ring-sky-200/70",
};

function Chip({ tone, children }: { tone: string; children: React.ReactNode }) {
  return <span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ${TONE_CLS[tone] ?? TONE_CLS.slate}`}>{children}</span>;
}

export function CaseSection({ userId, demoCase }: { userId: string; demoCase?: Case | null }) {
  const toast = useToast();
  const [c, setC] = useState<Case | null | undefined>(demoCase === undefined ? undefined : demoCase);
  const [pending, setPending] = useState<ActionRequest[]>([]);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (demoCase !== undefined) return;
    try {
      const list = await api.cases({ user_id: userId });
      const latest = list[0] ?? null;
      setC(latest ? await api.caseDetail(latest.case_id) : null);
    } catch {
      setC(null);
    }
  }, [userId, demoCase]);

  useEffect(() => {
    load();
    if (demoCase !== undefined) return;
    const id = setInterval(load, 8000);
    return () => clearInterval(id);
  }, [load, demoCase]);

  useEffect(() => setPending((c?.action_records ?? []).filter((a) => a.status === "pending_approval")), [c]);

  const decide = async (a: ActionRequest, approve: boolean) => {
    if (demoCase !== undefined) {
      toast("Chế độ demo: không thực hiện thật");
      return;
    }
    const note = approve ? undefined : prompt("Lý do từ chối (khách sẽ nhận được):") || undefined;
    if (!approve && !note) return;
    setBusy(a.action_id);
    try {
      const out = approve ? await api.approveAction(a.action_id, "Duyệt từ Workspace") : await api.rejectAction(a.action_id, note);
      toast(`${a.title}: ${ACTION_STATUS[out.status]?.label ?? out.status}${out.status === "blocked" ? ` (${out.note})` : ""}`, out.status === "blocked" ? "error" : "success");
      load();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thao tác thất bại", "error");
    } finally {
      setBusy(null);
    }
  };

  if (c === undefined) return <div className="h-16 animate-pulse rounded-lg bg-slate-100 dark:bg-white/5" />;
  if (!c) return <p className="text-[12.5px] text-slate-500">Hội thoại chưa có yêu cầu thao tác nào (hoàn tiền, đổi, bảo hành, huỷ, đổi địa chỉ).</p>;
  const st = CASE_STATUS[c.status] ?? { label: c.status, tone: "slate" };
  const options = (c.analysis?.options ?? []).filter((o) => o.feasible).slice(0, 3);
  const best = Math.max(1, ...options.map((o) => o.score));
  return (
    <div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[13.5px] font-semibold text-slate-900 dark:text-slate-100">{CASE_TYPE[c.type] ?? c.type}</span>
        <Chip tone={st.tone}>{st.label}</Chip>
        <span className="font-mono text-[11.5px] text-slate-400">{c.case_id}</span>
      </div>
      {c.order_id && <div className="mt-0.5 font-mono text-[12px] text-slate-500">Đơn {c.order_id}</div>}
      {options.length > 0 && (
        <div className="mt-3">
          <div className="mb-1.5 text-[11.5px] text-slate-500">Phương án đã so sánh</div>
          <ul className="space-y-2">
            {options.map((o) => (
              <li key={o.key}>
                <div className="flex items-baseline gap-2 text-[12.5px]">
                  <span className="truncate font-medium text-slate-800 dark:text-slate-100">{o.title}</span>
                  {o.key === c.analysis?.recommended && <Chip tone="blue">Đề xuất</Chip>}
                  {o.key === c.chosen && <Chip tone="green">Khách chọn</Chip>}
                  <span className="ml-auto font-mono text-[11.5px] text-slate-500">{o.score}</span>
                </div>
                <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-white/10">
                  <div className="h-full rounded-full bg-blue-600" style={{ width: `${(o.score / best) * 100}%` }} />
                </div>
                <div className="mt-0.5 text-[11.5px] text-slate-500">
                  {o.days[1] ? `${o.days[0]}–${o.days[1]} ngày` : "ngay"} · {o.approval ? `cần ${ROLE_VI[o.approval]} duyệt` : "tự động"}
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
      {pending.map((a) => (
        <div key={a.action_id} className="mt-3 rounded-lg border border-amber-200/80 bg-amber-50/60 p-3 dark:border-amber-500/20 dark:bg-amber-500/10">
          <div className="text-[12.5px] font-medium text-slate-800 dark:text-slate-100">{a.summary}</div>
          <div className="mt-0.5 text-[11.5px] text-slate-500">
            Cần {ROLE_VI[a.approval?.role ?? "agent"]} duyệt: {a.approval?.reason}
            {typeof a.facts?.amount === "number" ? ` · ${vnd(a.facts.amount as number)}` : ""}
          </div>
          <div className="mt-2 flex gap-2">
            <button disabled={busy === a.action_id} onClick={() => decide(a, true)} className="inline-flex h-7 items-center rounded-md bg-blue-600 px-2.5 text-[12px] font-medium text-white transition hover:bg-blue-700 disabled:opacity-50">
              Duyệt và thực hiện
            </button>
            <button disabled={busy === a.action_id} onClick={() => decide(a, false)} className="inline-flex h-7 items-center rounded-md border border-slate-200 bg-white px-2.5 text-[12px] font-medium text-slate-700 transition hover:bg-slate-50 dark:border-white/10 dark:bg-transparent dark:text-slate-200">
              Từ chối
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}
