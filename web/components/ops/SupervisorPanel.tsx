"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { useToast } from "@/components/ui";
import { api, ApiError, fmtTime, session } from "@/lib/api";
import type { CacheStats, Capability, Counterfactual, OpsDecision, OpsRun, RcaReport } from "@/lib/ops";
import { CAPABILITY_VI } from "@/lib/ops";
import { CfAssumptions, CfTable, Empty, Toolbar } from "./common";

// Supervisor vận hành: hỏi bằng câu tự nhiên (Supervisor chọn workflow), xem tín hiệu và quyết định chạy / bỏ qua kèm lý do,
// nhật ký các lần chạy, danh mục capability và semantic cache.

const SIGNAL_VI: Record<string, string> = {
  hours_since_proactive: "Giờ từ lần quét chủ động",
  late_shipments_unalerted: "Đơn quá hạn giao chưa cảnh báo",
  complaints_24h: "Khiếu nại / sự cố 24 giờ",
  complaints_prev_24h: "24 giờ trước đó",
  hours_since_rca: "Giờ từ lần phân tích nguyên nhân",
  unanswered_since_kg: "Câu chưa trả lời được (từ lần tìm trước)",
  hours_since_kg: "Giờ từ lần tìm lỗ hổng",
};
const EXAMPLES = ["Vì sao tuần này khiếu nại tăng?", "Bot đang thiếu tri thức gì?", "Có đơn nào giao trễ cần báo khách không?", "So sánh phương án cho đơn DH10023 bị lỗi"];

export function SupervisorPanel() {
  const toast = useToast();
  const [runs, setRuns] = useState<OpsRun[] | null>(null);
  const [sig, setSig] = useState<{ signals: Record<string, number | null>; decisions: OpsDecision[] } | null>(null);
  const [caps, setCaps] = useState<Capability[] | null>(null);
  const [cache, setCache] = useState<CacheStats | null>(null);
  const [goal, setGoal] = useState("");
  const [asking, setAsking] = useState(false);
  const [answer, setAnswer] = useState<{ capability: string | null; reason: string; run: OpsRun | null } | null>(null);
  const [cycling, setCycling] = useState(false);
  const isAdmin = session.staff()?.role === "admin";

  const load = useCallback(() => {
    api.opsRuns().then(setRuns).catch(() => setRuns([]));
    api.opsSignals().then(setSig).catch(() => {});
    api.cacheStats().then(setCache).catch(() => {});
  }, []);

  useEffect(() => {
    load();
    api.capabilities().then((c) => setCaps(c.capabilities)).catch(() => {});
  }, [load]);

  const ask = async (text: string) => {
    if (!text.trim()) return;
    setAsking(true);
    setAnswer(null);
    try {
      setAnswer(await api.opsAsk(text.trim()));
      load();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thất bại", "error");
    } finally {
      setAsking(false);
    }
  };

  const cycle = async () => {
    setCycling(true);
    try {
      const out = await api.opsCycle();
      toast(out.skipped || (out.runs.length ? `Đã chạy: ${out.runs.map((r) => CAPABILITY_VI[r.capability] ?? r.capability).join(", ")}` : "Supervisor quyết định không cần chạy gì"));
      load();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thất bại", "error");
    } finally {
      setCycling(false);
    }
  };

  const clearCache = async () => {
    if (!confirm("Xoá toàn bộ semantic cache?")) return;
    try {
      const r = await api.clearCache();
      toast(`Đã xoá ${r.deleted} câu trả lời trong cache`);
      load();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thất bại", "error");
    }
  };

  return (
    <div>
      <Toolbar title="Supervisor" hint="Quyết định khi nào gọi workflow nào dựa trên tín hiệu thật, ghi lý do cho mọi lần chạy">
        <button onClick={cycle} disabled={cycling} className="btn-primary h-7 px-2.5 text-[12px]">
          {cycling ? "Đang chạy…" : "Chạy chu kỳ ngay"}
        </button>
      </Toolbar>

      <div className="grid gap-5 p-4 xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
        <div className="space-y-5">
          {/* Hỏi Supervisor */}
          <section>
            <h3 className="section-head mb-3">Hỏi Supervisor</h3>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                ask(goal);
              }}
              className="flex gap-2"
            >
              <input value={goal} onChange={(e) => setGoal(e.target.value)} placeholder="Ví dụ: Vì sao tuần này khiếu nại tăng?" className="field" maxLength={500} />
              <button type="submit" disabled={asking || !goal.trim()} className="btn-primary shrink-0">
                {asking ? "Đang chạy…" : "Hỏi"}
              </button>
            </form>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {EXAMPLES.map((x) => (
                <button key={x} onClick={() => { setGoal(x); ask(x); }} className="rounded-full border border-rule px-2.5 py-0.5 text-[12px] text-muted transition hover:border-[var(--rule-strong)] hover:text-[var(--ink)]">
                  {x}
                </button>
              ))}
            </div>
            {answer && <AskResult a={answer} />}
          </section>

          {/* Nhật ký */}
          <section>
            <h3 className="section-head mb-3">Nhật ký Supervisor</h3>
            {!runs ? (
              <div className="skeleton h-24" />
            ) : runs.length === 0 ? (
              <Empty>Chưa có lần chạy nào.</Empty>
            ) : (
              <ul className="divide-y divide-[var(--rule)] rounded-[6px] border border-rule">
                {runs.slice(0, 25).map((r) => (
                  <li key={r.run_id} className="px-3 py-2 text-[12.5px]">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{CAPABILITY_VI[r.capability] ?? r.capability}</span>
                      <Badge tone={r.trigger === "schedule" ? "blue" : "slate"}>{r.trigger === "schedule" ? "Tự quyết định" : `Thủ công · ${r.by}`}</Badge>
                      {r.status !== "done" && <Badge tone={r.status === "failed" ? "red" : "amber"}>{r.status === "failed" ? "Lỗi" : "Đang chạy"}</Badge>}
                      <span className="num ml-auto text-[11px] text-muted">{fmtTime(r.started_at)}</span>
                    </div>
                    <div className="text-muted">Lý do: {r.reason}</div>
                    {(r.summary || r.error) && <div className="mt-0.5">{r.summary || r.error}</div>}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>

        <div className="space-y-5">
          {/* Tín hiệu + quyết định */}
          <section>
            <h3 className="section-head mb-3">Tín hiệu và quyết định hiện tại</h3>
            {!sig ? (
              <div className="skeleton h-32" />
            ) : (
              <>
                <dl className="divide-y divide-[var(--rule)] rounded-[6px] border border-rule text-[12.5px]">
                  {Object.entries(sig.signals).map(([k, v]) => (
                    <div key={k} className="flex justify-between gap-3 px-3 py-1.5">
                      <dt className="text-muted">{SIGNAL_VI[k] ?? k}</dt>
                      <dd className="num">{v == null ? "chưa có" : typeof v === "number" && !Number.isInteger(v) ? v.toFixed(1) : v}</dd>
                    </div>
                  ))}
                </dl>
                <ul className="mt-3 space-y-1.5">
                  {sig.decisions.map((d) => (
                    <li key={d.capability} className="flex gap-2 text-[12.5px]">
                      <span className={`mt-[6px] size-1.5 shrink-0 rounded-full ${d.run ? "bg-[var(--active)]" : "bg-slate-300 dark:bg-slate-600"}`} />
                      <span>
                        <b className="font-medium">{CAPABILITY_VI[d.capability] ?? d.capability}</b>: {d.run ? "sẽ chạy" : "bỏ qua"} · <span className="text-muted">{d.reason}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>

          {/* Semantic cache */}
          <section>
            <h3 className="section-head mb-3">Semantic cache</h3>
            {!cache ? (
              <div className="skeleton h-24" />
            ) : (
              <div className="text-[12.5px]">
                <div className="flex flex-wrap gap-x-4 gap-y-1">
                  <span>
                    Trúng cache 7 ngày: <b className="num">{Math.round(cache.hit_rate_7d * 100)}%</b> <span className="text-muted">({cache.hits_7d}/{cache.turns_7d} lượt)</span>
                  </span>
                  <span className="text-muted">
                    Kho {cache.store} · {cache.embedding ? "so khớp vector + từ khoá" : "so khớp từ khoá (chưa có embedding)"}
                  </span>
                </div>
                <ul className="mt-2 divide-y divide-[var(--rule)] rounded-[6px] border border-rule">
                  {Object.entries(cache.namespaces).map(([ns, v]) => (
                    <li key={ns} className="flex justify-between gap-3 px-3 py-1.5">
                      <span>{v.title}</span>
                      <span className="num text-muted">
                        {v.entries} câu · {v.hits} lần dùng
                      </span>
                    </li>
                  ))}
                </ul>
                {cache.top.length > 0 && (
                  <ul className="mt-2 space-y-1 text-[12px]">
                    {cache.top.slice(0, 5).map((t) => (
                      <li key={t.id} className="truncate">
                        <span className="num text-muted">{t.hits}×</span> “{t.question}”
                      </li>
                    ))}
                  </ul>
                )}
                {isAdmin && (
                  <button onClick={clearCache} className="btn-ghost mt-2 h-7 px-2.5 text-[12px]">
                    Xoá cache
                  </button>
                )}
              </div>
            )}
          </section>

          {/* Capability */}
          <section>
            <h3 className="section-head mb-3">Capability Supervisor có thể gọi</h3>
            <ul className="space-y-2">
              {(caps ?? []).map((c) => (
                <li key={c.key} className="text-[12.5px]">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-medium">{c.name}</span>
                    <Badge tone={c.kind === "agent" ? "slate" : "blue"}>{c.kind === "agent" ? "Agent" : "Workflow"}</Badge>
                    {c.uses_llm === false && <Badge tone="green">Không cần LLM</Badge>}
                  </div>
                  <div className="text-muted">Khi nào: {c.trigger}</div>
                  {c.actions.length > 0 && <div className="num text-[11px] text-muted">Thao tác: {c.actions.join(", ")}</div>}
                </li>
              ))}
            </ul>
          </section>
        </div>
      </div>
    </div>
  );
}

function AskResult({ a }: { a: { capability: string | null; reason: string; run: OpsRun | null } }) {
  const result = a.run?.result as (Counterfactual & RcaReport) | undefined;
  return (
    <div className="mt-3 rounded-[6px] border border-rule bg-[var(--panel)] px-3.5 py-3 text-[12.5px]">
      <div className="flex flex-wrap items-center gap-2">
        {a.capability ? <Badge tone="blue">{CAPABILITY_VI[a.capability] ?? a.capability}</Badge> : <Badge tone="amber">Chưa rõ yêu cầu</Badge>}
        <span className="text-muted">{a.reason}</span>
      </div>
      {a.run?.status === "failed" && <div className="mt-1.5 text-red-600">{a.run.error}</div>}
      {a.run?.summary && <p className="mt-1.5 text-[13px]">{a.run.summary}</p>}
      {a.capability === "counterfactual" && result?.options && (
        <div className="card mt-2">
          <CfTable data={result} />
          <div className="px-2.5 pb-2">
            <CfAssumptions cf={result} />
          </div>
        </div>
      )}
      {a.capability === "root_cause" && result?.causes && (
        <ul className="mt-2 space-y-1">
          {result.causes.slice(0, 4).map((c) => (
            <li key={`${c.category}:${c.key}`}>
              · <b className="font-medium">{c.title}</b> <span className="text-muted">— {c.hypothesis}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
