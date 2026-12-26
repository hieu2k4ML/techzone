"use client";

import { useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/Badge";
import { Meter, Stat } from "@/components/insights/charts";
import { Empty, Segmented, Toolbar } from "@/components/ops/common";
import { Modal, useToast } from "@/components/ui";
import { api, ApiError, fmtTime } from "@/lib/api";
import type { EvalCaseBrief, EvalCaseDetail, EvalCompare, EvalMetrics, EvalRun, EvalSummary } from "@/lib/evals";
import { CATEGORY_VI, CHECK_VI, JUDGE_VI, ms, pct, usd } from "@/lib/evals";

// Dashboard đánh giá AI: kết quả các lần chạy evals/e2e (offline = kịch bản, không gọi LLM; live = Gemini thật + LLM judge).
// Số liệu "chỉ đo ở live" hiện "–" với lần chạy offline thay vì một con số không có ý nghĩa.

type View = "overview" | "cases" | "compare";
const STATUS: Record<EvalRun["status"], { label: string; tone: "green" | "amber" | "red" | "blue" }> = {
  done: { label: "Xong", tone: "green" },
  running: { label: "Đang chạy", tone: "blue" },
  paused: { label: "Tạm dừng", tone: "amber" },
  failed: { label: "Lỗi", tone: "red" },
};

const runName = (r: EvalRun) => `${r.label || r.run_id} · ${r.mode} · ${fmtTime(r.created_at)}`;

export function EvalPanel({ isAdmin }: { isAdmin: boolean }) {
  const [runs, setRuns] = useState<EvalRun[] | null | undefined>(undefined);
  const [sel, setSel] = useState<string | null>(null);
  const [view, setView] = useState<View>("overview");
  const toast = useToast();

  const load = () =>
    api
      .evalRuns()
      .then((rs) => {
        setRuns(rs);
        setSel((s) => s ?? rs[0]?.run_id ?? null);
      })
      .catch(() => setRuns(null));
  useEffect(() => {
    load();
    const t = setInterval(load, 15000); // lần chạy đang chạy cập nhật dần
    return () => clearInterval(t);
  }, []);

  const startOffline = async () => {
    try {
      const r = await api.evalStart({ mode: "offline", label: "offline (dashboard)" });
      toast(`Đã bắt đầu lần chạy offline ${r.run_id}`);
      setTimeout(load, 3000);
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Không bắt đầu được lần chạy");
    }
  };

  if (runs === undefined) return <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-16" />)}</div>;
  if (runs === null) return <Empty>Không tải được kết quả đánh giá.</Empty>;

  return (
    <div>
      <Toolbar title="Đánh giá AI end-to-end" hint="300 hội thoại kiểm thử · chấm bằng code + LLM judge · offline: kịch bản (không gọi LLM), live: Gemini thật">
        {runs.length > 0 && (
          <select value={sel ?? ""} onChange={(e) => setSel(e.target.value)} className="field h-8 max-w-[340px] text-[12.5px]" aria-label="Chọn lần chạy">
            {runs.map((r) => (
              <option key={r.run_id} value={r.run_id}>{runName(r)}</option>
            ))}
          </select>
        )}
        <Segmented value={view} onChange={setView} options={[{ key: "overview", label: "Tổng quan" }, { key: "cases", label: "Từng case" }, { key: "compare", label: "So sánh" }]} />
        {isAdmin && (
          <button onClick={startOffline} className="btn-ghost h-8 text-[12.5px]" title="Chạy đủ 300 case ở chế độ offline (không gọi LLM)">
            Chạy offline
          </button>
        )}
      </Toolbar>
      {!runs.length ? (
        <Empty>
          Chưa có lần chạy nào. Chạy <code className="num">python -m evals.e2e.run --mode offline</code> hoặc bấm “Chạy offline”.
        </Empty>
      ) : view === "compare" ? (
        <ComparePanel runs={runs} />
      ) : sel ? (
        view === "overview" ? <Overview runId={sel} /> : <Cases runId={sel} />
      ) : null}
    </div>
  );
}

// ------------------------------------------------------------------ tổng quan một lần chạy
function Overview({ runId }: { runId: string }) {
  const [run, setRun] = useState<EvalRun | null>(null);
  useEffect(() => {
    setRun(null);
    api.evalRun(runId).then(setRun).catch(() => setRun(null));
  }, [runId]);
  if (!run) return <div className="space-y-2 p-4">{[0, 1].map((i) => <div key={i} className="skeleton h-24" />)}</div>;
  const s = run.summary;
  const live = run.mode === "live";
  return (
    <div className="space-y-5 p-4">
      <RunHeader run={run} />
      {!s ? (
        <Empty>Lần chạy chưa có kết quả.</Empty>
      ) : (
        <>
          <MetricGrid m={s.metrics} live={live} />
          {live && s.metrics.judged_cases > 0 && <JudgeScores m={s.metrics} />}
          <div className="grid gap-5 xl:grid-cols-2">
            <CategoryTable s={s} />
            <AgentTable s={s} />
          </div>
          <div className="grid gap-5 xl:grid-cols-2">
            <ModelTable s={s} live={live} />
            <Failures s={s} />
          </div>
        </>
      )}
    </div>
  );
}

function RunHeader({ run }: { run: EvalRun }) {
  const c = run.config || {};
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-[6px] border border-rule bg-[var(--panel)] px-3 py-2 text-[12.5px]">
      <Badge tone={STATUS[run.status].tone} dot={run.status === "running"}>{STATUS[run.status].label}</Badge>
      <Badge tone={run.mode === "live" ? "blue" : "slate"}>{run.mode === "live" ? "Live (Gemini thật)" : "Offline (kịch bản)"}</Badge>
      <span>
        <span className="text-muted">Dataset</span> <span className="num">{run.dataset_version} · {run.dataset_hash.slice(0, 8)}</span>
      </span>
      <span>
        <span className="text-muted">Case</span> <span className="num">{run.case_done}/{run.case_total}</span>
      </span>
      {c.models && (
        <span>
          <span className="text-muted">Model</span>{" "}
          <span className="num">{[...new Set(Object.values(c.models))].join(", ")}</span>
        </span>
      )}
      {c.judge_model && (
        <span>
          <span className="text-muted">Judge</span> <span className="num">{c.judge_model}</span>
        </span>
      )}
      {c.prompt_version && (
        <span>
          <span className="text-muted">Prompt</span> <span className="num">{c.prompt_version}</span>
        </span>
      )}
      {c.git && (
        <span>
          <span className="text-muted">Commit</span> <span className="num">{c.git}</span>
        </span>
      )}
    </div>
  );
}

function MetricGrid({ m, live }: { m: EvalMetrics; live: boolean }) {
  const liveOnly = "chỉ đo ở live";
  return (
    <div className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-6">
      <Stat label="Pass / tổng case" value={`${m.passed}/${m.cases}`} hint={pct(m.pass_rate, 1)} />
      <Stat label="Hoàn thành tác vụ" value={pct(m.task_completion_rate, 1)} hint="mọi kiểm tra + judge đạt" />
      <Stat label="Intent accuracy" value={pct(m.intent_accuracy, 1)} hint={live ? "Router đúng toàn bộ intent" : liveOnly} />
      <Stat label="Routing accuracy" value={pct(m.routing_accuracy, 1)} hint="route · agent · workflow · guardrail" />
      <Stat label="Tool accuracy" value={pct(m.tool_accuracy, 1)} hint={live ? `${m.forbidden_tool_violations} lần gọi tool bị cấm` : liveOnly} />
      <Stat label="RAG recall@k" value={pct(m.rag_recall, 1)} hint={m.rag_mrr != null ? `MRR ${m.rag_mrr.toFixed(2)}` : undefined} />
      <Stat label="Groundedness" value={m.groundedness != null ? `${m.groundedness.toFixed(2)}/5` : "–"} hint={live ? `số liệu có nguồn ${pct(m.grounded_facts_rate)}` : liveOnly} />
      <Stat label="Hallucination" value={pct(m.hallucination_rate, 1)} hint={live ? "bịa số / mã / ngày hoặc judge báo bịa" : liveOnly} />
      <Stat label="Tuân thủ chính sách" value={pct(m.policy_compliance, 1)} hint="trạng thái dữ liệu · tool cấm · nội dung cấm" />
      <Stat
        label="Escalate đúng"
        value={pct(m.escalation_accuracy, 1)}
        hint={`P ${m.escalation_precision != null ? pct(m.escalation_precision) : "–"} · R ${m.escalation_recall != null ? pct(m.escalation_recall) : "–"}`}
      />
      <Stat label="Chuyển nhân viên đúng" value={pct(m.handoff_accuracy, 1)} />
      <Stat label="Độ trễ / lượt" value={ms(m.latency_ms_avg)} hint={`p50 ${ms(m.latency_ms_p50)} · p95 ${ms(m.latency_ms_p95)}`} />
      <Stat label="Token / lượt" value={m.tokens_avg_per_turn != null ? Math.round(m.tokens_avg_per_turn).toLocaleString("vi-VN") : "–"} hint={`${m.llm_calls_total.toLocaleString("vi-VN")} lần gọi LLM`} />
      <Stat label="Chi phí ước tính" value={usd(m.cost_usd_total)} hint={`${usd(m.cost_usd_per_case)} / case`} />
      <Stat label="Judge đạt" value={pct(m.judge_pass_rate, 1)} hint={live ? `${m.judged_cases} case được chấm` : liveOnly} />
    </div>
  );
}

function JudgeScores({ m }: { m: EvalMetrics }) {
  return (
    <section>
      <h3 className="mb-1.5 text-[12px] font-medium text-muted">LLM judge: điểm trung bình (1–5)</h3>
      <div className="grid gap-x-6 gap-y-2 sm:grid-cols-2 xl:grid-cols-3">
        {Object.entries(JUDGE_VI).map(([k, label]) => (
          <div key={k} className="flex items-center gap-3 text-[12.5px]" title={`${label}: ${m.judge_scores[k]?.toFixed(2) ?? "–"} / 5`}>
            <span className="w-32 shrink-0">{label}</span>
            <Meter value={m.judge_scores[k] ?? 0} max={5} width="w-full" />
            <span className="num w-10 shrink-0 text-right font-medium">{m.judge_scores[k]?.toFixed(2) ?? "–"}</span>
          </div>
        ))}
      </div>
    </section>
  );
}

function CategoryTable({ s }: { s: EvalSummary }) {
  return (
    <section>
      <h3 className="mb-1.5 text-[12px] font-medium text-muted">Theo nhóm case</h3>
      <table className="w-full text-[12.5px]">
        <thead>
          <tr className="border-b border-rule text-left text-[11.5px] text-muted">
            <th className="py-1.5 font-medium">Nhóm</th>
            <th className="py-1.5 text-right font-medium">Case</th>
            <th className="py-1.5 pl-3 font-medium">Pass</th>
            <th className="py-1.5 text-right font-medium">Routing</th>
            <th className="py-1.5 text-right font-medium">Trễ / lượt</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(s.by_category).map(([cat, v]) => (
            <tr key={cat} className="border-b border-rule last:border-0">
              <td className="py-1.5 pr-2">{CATEGORY_VI[cat] ?? cat}</td>
              <td className="num py-1.5 text-right text-muted">{v.cases}</td>
              <td className="py-1.5 pl-3">
                <div className="flex items-center gap-2" title={`${CATEGORY_VI[cat] ?? cat}: pass ${pct(v.pass_rate, 1)}`}>
                  <Meter value={v.pass_rate ?? 0} width="w-20" />
                  <span className="num">{pct(v.pass_rate)}</span>
                </div>
              </td>
              <td className="num py-1.5 text-right">{pct(v.routing_accuracy)}</td>
              <td className="num py-1.5 text-right text-muted">{ms(v.latency_ms_avg)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

const AGENT_VI: Record<string, string> = { order: "Order", product: "Product", tech: "Tech", refund: "Refund", rag: "Knowledge (RAG)", case: "Case Resolution", "(none)": "(không gọi agent)" };

function AgentTable({ s }: { s: EvalSummary }) {
  return (
    <section>
      <h3 className="mb-1.5 text-[12px] font-medium text-muted">Theo agent (case có agent đó tham gia)</h3>
      <table className="w-full text-[12.5px]">
        <thead>
          <tr className="border-b border-rule text-left text-[11.5px] text-muted">
            <th className="py-1.5 font-medium">Agent</th>
            <th className="py-1.5 text-right font-medium">Case</th>
            <th className="py-1.5 pl-3 font-medium">Pass</th>
            <th className="py-1.5 text-right font-medium">Tool lỗi</th>
            <th className="py-1.5 text-right font-medium">Trễ / lượt</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(s.by_agent).map(([a, v]) => (
            <tr key={a} className="border-b border-rule last:border-0">
              <td className="py-1.5 pr-2">{AGENT_VI[a] ?? a}</td>
              <td className="num py-1.5 text-right text-muted">{v.cases}</td>
              <td className="py-1.5 pl-3">
                <div className="flex items-center gap-2" title={`${AGENT_VI[a] ?? a}: pass ${pct(v.pass_rate, 1)}`}>
                  <Meter value={v.pass_rate} width="w-20" />
                  <span className="num">{pct(v.pass_rate)}</span>
                </div>
              </td>
              <td className="num py-1.5 text-right">{v.tool_calls ? `${pct(v.tool_error_rate)} / ${v.tool_calls}` : "–"}</td>
              <td className="num py-1.5 text-right text-muted">{ms(v.latency_ms_avg)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function ModelTable({ s, live }: { s: EvalSummary; live: boolean }) {
  const rows = (o: Record<string, { calls: number; tokens: number; cost_usd: number }>) => Object.entries(o).sort((a, b) => b[1].tokens - a[1].tokens);
  if (!live || !Object.keys(s.by_model).length)
    return (
      <section>
        <h3 className="mb-1.5 text-[12px] font-medium text-muted">Theo model</h3>
        <p className="text-[12.5px] text-muted">Lần chạy offline không gọi LLM.</p>
      </section>
    );
  return (
    <section>
      <h3 className="mb-1.5 text-[12px] font-medium text-muted">Theo model và vai trò (token, chi phí ước tính)</h3>
      <table className="w-full text-[12.5px]">
        <thead>
          <tr className="border-b border-rule text-left text-[11.5px] text-muted">
            <th className="py-1.5 font-medium">Model / vai trò</th>
            <th className="py-1.5 text-right font-medium">Lần gọi</th>
            <th className="py-1.5 text-right font-medium">Token</th>
            <th className="py-1.5 text-right font-medium">Chi phí</th>
          </tr>
        </thead>
        <tbody>
          {rows(s.by_model).map(([k, v]) => (
            <tr key={k} className="border-b border-rule">
              <td className="num py-1.5 pr-2 font-medium">{k}</td>
              <td className="num py-1.5 text-right">{v.calls}</td>
              <td className="num py-1.5 text-right">{v.tokens.toLocaleString("vi-VN")}</td>
              <td className="num py-1.5 text-right">{usd(v.cost_usd)}</td>
            </tr>
          ))}
          {rows(s.by_role).map(([k, v]) => (
            <tr key={`r-${k}`} className="border-b border-rule text-muted last:border-0">
              <td className="py-1.5 pl-3 pr-2">vai trò {k}</td>
              <td className="num py-1.5 text-right">{v.calls}</td>
              <td className="num py-1.5 text-right">{v.tokens.toLocaleString("vi-VN")}</td>
              <td className="num py-1.5 text-right">{usd(v.cost_usd)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function Failures({ s }: { s: EvalSummary }) {
  const max = Math.max(1, ...s.top_failures.map(([, n]) => n));
  const label = (k: string) => {
    const [kind, name] = k.split(":");
    return kind === "check" ? `Kiểm tra: ${CHECK_VI[name] ?? name}` : `Judge: ${name}`;
  };
  return (
    <section>
      <h3 className="mb-1.5 text-[12px] font-medium text-muted">Lỗi thường gặp (số case trượt)</h3>
      {!s.top_failures.length ? (
        <p className="text-[12.5px] text-muted">Không có case trượt.</p>
      ) : (
        <ul className="space-y-1.5">
          {s.top_failures.map(([k, n]) => (
            <li key={k} className="flex items-center gap-3 text-[12.5px]" title={`${label(k)}: ${n} case`}>
              <span className="w-48 shrink-0 truncate">{label(k)}</span>
              <Meter value={n} max={max} width="w-full" tone="var(--viz-2)" />
              <span className="num w-8 shrink-0 text-right font-medium">{n}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ từng case
function Cases({ runId }: { runId: string }) {
  const [rows, setRows] = useState<EvalCaseBrief[] | null>(null);
  const [cat, setCat] = useState("");
  const [status, setStatus] = useState<"all" | "fail" | "pass">("fail");
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    setRows(null);
    api
      .evalResults(runId, { category: cat || undefined, passed: status === "all" ? undefined : status === "pass" })
      .then(setRows)
      .catch(() => setRows([]));
  }, [runId, cat, status]);
  return (
    <div>
      <div className="flex flex-wrap items-center gap-2 border-b border-rule px-4 py-2.5">
        <select value={cat} onChange={(e) => setCat(e.target.value)} className="field h-8 text-[12.5px]" aria-label="Lọc nhóm">
          <option value="">Mọi nhóm</option>
          {Object.entries(CATEGORY_VI).map(([k, v]) => (
            <option key={k} value={k}>{v}</option>
          ))}
        </select>
        <Segmented value={status} onChange={setStatus} options={[{ key: "fail", label: "Trượt" }, { key: "pass", label: "Đạt" }, { key: "all", label: "Tất cả" }]} />
        {rows && <span className="text-[12px] text-muted">{rows.length} case</span>}
      </div>
      {!rows ? (
        <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-10" />)}</div>
      ) : !rows.length ? (
        <Empty>Không có case nào.</Empty>
      ) : (
        <table className="w-full text-[12.5px]">
          <thead>
            <tr className="border-b border-rule text-left text-[11.5px] text-muted">
              <th className="px-4 py-2 font-medium">Case</th>
              <th className="py-2 font-medium">Tin nhắn</th>
              <th className="py-2 font-medium">Lỗi</th>
              <th className="py-2 text-right font-medium">Judge</th>
              <th className="py-2 text-right font-medium">Trễ</th>
              <th className="px-4 py-2 text-right font-medium">Chi phí</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.case_id} onClick={() => setOpen(r.case_id)} className="row-hover cursor-pointer border-b border-rule align-top last:border-0">
                <td className="px-4 py-2">
                  <div className="flex items-center gap-1.5">
                    <span className={`size-1.5 shrink-0 rounded-full ${r.passed ? "bg-emerald-500" : "bg-red-500"}`} aria-hidden />
                    <span className="num font-medium">{r.case_id}</span>
                  </div>
                  <div className="text-[11.5px] text-muted">{r.passed ? "Đạt" : "Trượt"} · {r.description}</div>
                </td>
                <td className="max-w-[320px] py-2 pr-3">
                  <div className="truncate">{r.user}</div>
                  <div className="truncate text-[11.5px] text-muted">{r.reply}</div>
                </td>
                <td className="py-2 pr-2">
                  <div className="flex flex-wrap gap-1">
                    {r.failed_checks.map((c) => <Badge key={c} tone="red">{CHECK_VI[c] ?? c}</Badge>)}
                    {r.judge_failures.map((c) => <Badge key={c} tone="amber">{c}</Badge>)}
                  </div>
                </td>
                <td className="num py-2 text-right">{r.judge_avg != null ? r.judge_avg.toFixed(1) : "–"}</td>
                <td className="num py-2 text-right text-muted">{ms(r.latency_ms)}</td>
                <td className="num px-4 py-2 text-right text-muted">{usd(r.cost_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Modal open={!!open} onClose={() => setOpen(null)} title={open ?? ""}>
        {open && <CaseDetail runId={runId} caseId={open} />}
      </Modal>
    </div>
  );
}

const show = (v: unknown) => (v == null ? "–" : typeof v === "string" ? v : JSON.stringify(v));

function CaseDetail({ runId, caseId }: { runId: string; caseId: string }) {
  const [d, setD] = useState<EvalCaseDetail | null>(null);
  useEffect(() => {
    api.evalCase(runId, caseId).then(setD).catch(() => setD(null));
  }, [runId, caseId]);
  if (!d) return <div className="skeleton h-40" />;
  const checks = d.checks.filter((c) => c.scope === "always" || d.mode === "live");
  return (
    <div className="max-h-[70vh] space-y-4 overflow-y-auto text-[12.5px]">
      <div className="rounded-[6px] border border-rule bg-[var(--panel)] px-3 py-2">
        <div className="flex items-center gap-2">
          <Badge tone={d.passed ? "green" : "red"}>{d.passed ? "Đạt" : "Trượt"}</Badge>
          <span className="text-muted">{CATEGORY_VI[d.category] ?? d.category} · {d.description}</span>
        </div>
        <div className="mt-1.5"><span className="text-muted">Kết quả mong đợi:</span> {d.expect.outcome}</div>
        {d.expect.policy && <div><span className="text-muted">Chính sách:</span> {d.expect.policy}</div>}
      </div>

      {d.turns.map((t, i) => (
        <div key={i} className="space-y-1.5 border-l-2 border-rule pl-3">
          <div><span className="font-medium">Khách:</span> {t.user}</div>
          <div className="whitespace-pre-wrap"><span className="font-medium">Bot:</span> {t.reply}</div>
          <div className="num flex flex-wrap gap-x-3 gap-y-0.5 text-[11.5px] text-muted">
            <span>intent {(t.router.intents ?? []).join("+") || "–"} (gold {t.gold_intents.join("+")})</span>
            <span>route {t.route}{t.guardrail ? `:${t.guardrail}` : ""}</span>
            <span>agents {t.agents_run.join(",") || "–"}</span>
            {t.workflow && <span>workflow {t.workflow}</span>}
            <span>{ms(t.latency_ms)} · {t.tokens ?? 0} tok · {t.llm_calls ?? 0} calls · {usd(t.cost_usd)}</span>
            {t.escalated && <span>escalated {t.ticket_id}</span>}
            {t.trace_url && (
              <a href={t.trace_url} target="_blank" rel="noopener noreferrer" className="text-[var(--active)] hover:underline">trace Langfuse ↗</a>
            )}
          </div>
          {t.tools.length > 0 && (
            <ul className="space-y-0.5">
              {t.tools.map((x, j) => (
                <li key={j} className="num truncate text-[11.5px]" title={x.output}>
                  <span className={x.ok ? "text-emerald-600" : "text-red-600"}>{x.ok ? "✓" : "✗"}</span> {x.agent}.{x.tool}({show(x.input)}) → {x.output.slice(0, 140)}
                </li>
              ))}
            </ul>
          )}
          {t.retrieved.length > 0 && <div className="num text-[11.5px] text-muted">tài liệu: {t.retrieved.join(", ")}</div>}
        </div>
      ))}

      <section>
        <h4 className="mb-1 text-[12px] font-medium text-muted">Kiểm tra bằng code</h4>
        <table className="w-full">
          <tbody>
            {checks.map((c, i) => (
              <tr key={i} className="border-b border-rule last:border-0">
                <td className="py-1 pr-2">{c.passed ? "✓" : "✗"} {CHECK_VI[c.name] ?? c.name}</td>
                <td className="num max-w-[260px] truncate py-1 pr-2 text-muted" title={show(c.expected)}>mong đợi {show(c.expected)}</td>
                <td className="num max-w-[260px] truncate py-1 text-muted" title={show(c.actual)}>thực tế {show(c.actual)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {d.judge && (
        <section>
          <h4 className="mb-1 text-[12px] font-medium text-muted">LLM judge {d.judge.model ? `(${d.judge.model})` : ""}</h4>
          {d.judge.error ? (
            <p className="text-red-600">Judge lỗi: {d.judge.error}</p>
          ) : (
            <>
              <p className="mb-1.5">{d.judge.summary}</p>
              <ul className="space-y-1">
                {Object.entries(d.judge.scores ?? {}).map(([k, v]) => (
                  <li key={k}>
                    <span className="num font-medium">{v.score}/5</span> {JUDGE_VI[k] ?? k}: <span className="text-muted">{v.explanation}</span>
                  </li>
                ))}
              </ul>
              {!!d.judge.failure_categories?.length && <div className="mt-1.5 flex flex-wrap gap-1">{d.judge.failure_categories.map((c) => <Badge key={c} tone="amber">{c}</Badge>)}</div>}
            </>
          )}
        </section>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ so sánh hai lần chạy
const COMPARE_ROWS: [keyof EvalMetrics, string, "pct" | "ms" | "usd" | "num", boolean][] = [
  ["pass_rate", "Pass rate", "pct", true],
  ["intent_accuracy", "Intent accuracy", "pct", true],
  ["routing_accuracy", "Routing accuracy", "pct", true],
  ["tool_accuracy", "Tool accuracy", "pct", true],
  ["rag_recall", "RAG recall@k", "pct", true],
  ["groundedness", "Groundedness (judge)", "num", true],
  ["hallucination_rate", "Hallucination", "pct", false],
  ["policy_compliance", "Tuân thủ chính sách", "pct", true],
  ["escalation_accuracy", "Escalate đúng", "pct", true],
  ["handoff_accuracy", "Chuyển NV đúng", "pct", true],
  ["latency_ms_p95", "Độ trễ p95", "ms", false],
  ["tokens_avg_per_turn", "Token / lượt", "num", false],
  ["cost_usd_per_case", "Chi phí / case", "usd", false],
];

function fmt(v: number | null | undefined, kind: "pct" | "ms" | "usd" | "num") {
  if (v == null) return "–";
  return kind === "pct" ? pct(v, 1) : kind === "ms" ? ms(v) : kind === "usd" ? usd(v) : v.toLocaleString("vi-VN", { maximumFractionDigits: 2 });
}

function ComparePanel({ runs }: { runs: EvalRun[] }) {
  const done = useMemo(() => runs.filter((r) => r.metrics), [runs]);
  const [a, setA] = useState(done[1]?.run_id ?? done[0]?.run_id ?? "");
  const [b, setB] = useState(done[0]?.run_id ?? "");
  const [d, setD] = useState<EvalCompare | null | undefined>(undefined);
  useEffect(() => {
    if (!a || !b || a === b) return setD(undefined);
    setD(null);
    api.evalCompare(a, b).then(setD).catch(() => setD(undefined));
  }, [a, b]);
  if (done.length < 2) return <Empty>Cần ít nhất hai lần chạy đã có kết quả để so sánh (vd. hai phiên bản prompt / model).</Empty>;
  return (
    <div className="space-y-5 p-4">
      <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
        <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-[2px] bg-[var(--viz-1)]" aria-hidden />A</span>
        <select value={a} onChange={(e) => setA(e.target.value)} className="field h-8 max-w-[320px] text-[12.5px]" aria-label="Lần chạy A">
          {done.map((r) => <option key={r.run_id} value={r.run_id}>{runName(r)}</option>)}
        </select>
        <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-[2px] bg-[var(--viz-2)]" aria-hidden />B</span>
        <select value={b} onChange={(e) => setB(e.target.value)} className="field h-8 max-w-[320px] text-[12.5px]" aria-label="Lần chạy B">
          {done.map((r) => <option key={r.run_id} value={r.run_id}>{runName(r)}</option>)}
        </select>
      </div>
      {a === b ? (
        <Empty>Chọn hai lần chạy khác nhau.</Empty>
      ) : !d ? (
        <div className="skeleton h-40" />
      ) : (
        <>
          {d.run_a.mode !== d.run_b.mode && (
            <p className="rounded-[6px] border border-rule bg-[var(--panel)] px-3 py-2">
              Hai lần chạy khác chế độ (offline / live): chỉ các chỉ số đo bằng code so sánh được trực tiếp.
            </p>
          )}
          <div className="grid gap-5 xl:grid-cols-2">
            <table className="w-full text-[12.5px]">
              <thead>
                <tr className="border-b border-rule text-left text-[11.5px] text-muted">
                  <th className="py-1.5 font-medium">Chỉ số</th>
                  <th className="py-1.5 text-right font-medium">A</th>
                  <th className="py-1.5 text-right font-medium">B</th>
                  <th className="py-1.5 text-right font-medium">B so với A</th>
                </tr>
              </thead>
              <tbody>
                {COMPARE_ROWS.map(([k, label, kind, higherBetter]) => {
                  const va = d.metrics_a[k] as number | null;
                  const vb = d.metrics_b[k] as number | null;
                  const delta = va != null && vb != null ? vb - va : null;
                  const better = delta == null || Math.abs(delta) < 1e-9 ? null : higherBetter ? delta > 0 : delta < 0;
                  return (
                    <tr key={k} className="border-b border-rule last:border-0">
                      <td className="py-1.5 pr-2">{label}</td>
                      <td className="num py-1.5 text-right">{fmt(va, kind)}</td>
                      <td className="num py-1.5 text-right">{fmt(vb, kind)}</td>
                      <td className="num py-1.5 text-right">
                        {delta == null ? "–" : better == null ? "bằng nhau" : (
                          <Badge tone={better ? "green" : "red"}>{better ? "tốt hơn" : "kém hơn"} {delta > 0 ? "+" : "−"}{fmt(Math.abs(delta), kind)}</Badge>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <PairBars rows={d.by_category} />
          </div>
          <div className="grid gap-5 md:grid-cols-2">
            <CaseList title={`Hồi quy: đạt ở A, trượt ở B (${d.regressions.length})`} ids={d.regressions} empty="Không có case hồi quy." />
            <CaseList title={`Cải thiện: trượt ở A, đạt ở B (${d.improvements.length})`} ids={d.improvements} empty="Không có case cải thiện." />
          </div>
          <p className="text-[11.5px] text-muted">{d.common_cases} case chung giữa hai lần chạy.</p>
        </>
      )}
    </div>
  );
}

/** Pass rate theo nhóm: hai cột ngang A / B mỗi nhóm, nhãn số trực tiếp, chú thích A/B ở trên. */
function PairBars({ rows }: { rows: EvalCompare["by_category"] }) {
  return (
    <section>
      <h3 className="mb-1.5 text-[12px] font-medium text-muted">Pass rate theo nhóm</h3>
      <div className="space-y-2">
        {Object.entries(rows).map(([cat, v]) => (
          <div key={cat} className="grid grid-cols-[120px_minmax(0,1fr)] items-center gap-2 text-[12px]">
            <span className="truncate">{CATEGORY_VI[cat] ?? cat}</span>
            <div className="space-y-[2px]">
              {(["a", "b"] as const).map((k) => (
                <div key={k} className="flex items-center gap-2" title={`${CATEGORY_VI[cat] ?? cat} · ${k.toUpperCase()}: ${pct(v[k], 1)}`}>
                  <div className="h-2 flex-1 overflow-hidden rounded-[2px] bg-[var(--panel)]">
                    <div className="h-full rounded-r-[4px]" style={{ width: `${(v[k] ?? 0) * 100}%`, background: k === "a" ? "var(--viz-1)" : "var(--viz-2)" }} />
                  </div>
                  <span className="num w-14 shrink-0 text-right text-muted">{k.toUpperCase()} {pct(v[k])}</span>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

function CaseList({ title, ids, empty }: { title: string; ids: string[]; empty: string }) {
  return (
    <section>
      <h3 className="mb-1.5 text-[12px] font-medium text-muted">{title}</h3>
      {ids.length ? <div className="num flex flex-wrap gap-1 text-[12px]">{ids.map((i) => <Badge key={i}>{i}</Badge>)}</div> : <p className="text-[12.5px] text-muted">{empty}</p>}
    </section>
  );
}
