"use client";

import { Fragment, useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Empty, Segmented, Toolbar } from "@/components/ops/common";
import { ForecastChart, Meter, Stat } from "@/components/insights/charts";
import { api, vnd } from "@/lib/api";
import type { Forecast, PriorityOut, ValueOverview } from "@/lib/insights";
import { JOURNEY_STATUS, METRIC_VI, pct, SENTIMENT_VI, shortVnd } from "@/lib/insights";

// Giá trị & ưu tiên: hàng đợi việc chăm sóc xếp theo tiêu chí kinh doanh (giá trị khách, mức nghiêm trọng, cảm xúc, SLA, tiền,
// rủi ro rời bỏ, nguy cơ không hài lòng); giá trị vòng đời + phân khúc; dự báo xu hướng theo tuần.

type View = "priority" | "clv" | "forecast";
const TIER_TONE = { P1: "red", P2: "amber", P3: "slate" } as const;
const KIND_VI: Record<string, string> = { ticket: "Phiếu", refund: "Hoàn tiền", action: "Thao tác", case: "Ca tự động", alert: "Cảnh báo" };

export function ValuePanel() {
  const [view, setView] = useState<View>("priority");
  return (
    <div>
      <Toolbar title="Giá trị khách hàng & ưu tiên chăm sóc" hint="Ưu tiên nguồn lực theo giá trị vòng đời, mức nghiêm trọng, cảm xúc, SLA và khả năng hài lòng">
        <Segmented value={view} onChange={setView} options={[{ key: "priority", label: "Hàng đợi ưu tiên" }, { key: "clv", label: "Giá trị vòng đời" }, { key: "forecast", label: "Dự báo" }]} />
      </Toolbar>
      {view === "priority" ? <PriorityView /> : view === "clv" ? <ClvView /> : <ForecastView />}
    </div>
  );
}

function PriorityView() {
  const [d, setD] = useState<PriorityOut | null | undefined>(undefined);
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    api.priority().then(setD).catch(() => setD(null));
  }, []);
  if (d === undefined) return <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-12" />)}</div>;
  if (!d || !d.total) return <Empty>Không có việc nào đang chờ (phiếu mở, hoàn tiền / thao tác chờ duyệt, ca chờ khách, cảnh báo).</Empty>;
  return (
    <div className="space-y-4 p-4">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
        <Stat label="Việc đang chờ" value={d.total} />
        <Stat label="P1 · xử lý ngay" value={d.tiers.P1} />
        <Stat label="P2 · trong ca" value={d.tiers.P2} />
        <Stat label="P3 · thông thường" value={d.tiers.P3} />
        <Stat label="Đã quá SLA" value={d.breached} />
      </div>
      <div className="text-[11.5px] text-muted">
        Điểm 0-100 = {Object.entries(d.weights).map(([k, w]) => `${d.factor_labels[k]} ${Math.round(w * 100)}%`).join(" · ")}
      </div>
      <div className="scroll-thin overflow-x-auto">
        <table className="w-full text-[12.5px]">
          <thead>
            <tr className="panel border-b border-rule text-left text-[11.5px] text-muted">
              {["Mức", "Việc", "Khách", "Chờ / SLA", "Điểm", "Khả năng hài lòng", "Lý do chính"].map((h) => <th key={h} className="whitespace-nowrap px-2.5 py-1.5 font-medium">{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {d.items.map((it) => (
              <Fragment key={it.id}>
                <tr onClick={() => setOpen(open === it.id ? null : it.id)} className="cursor-pointer border-b border-rule hover:bg-[var(--hover)]">
                  <td className="px-2.5 py-2"><Badge tone={TIER_TONE[it.tier]}>{it.tier}</Badge></td>
                  <td className="px-2.5 py-2">
                    <div className="font-medium">{it.title}</div>
                    <div className="num text-[11px] text-muted">{KIND_VI[it.kind]} · {it.id}{it.amount ? ` · ${vnd(it.amount)}` : ""}</div>
                  </td>
                  <td className="px-2.5 py-2">
                    <div>{it.customer_name ?? <span className="text-muted">Chưa xác định</span>}</div>
                    <div className="text-[11px] text-muted">{[it.segment, it.clv ? `CLV ${shortVnd(it.clv)}` : null, it.sentiment ? SENTIMENT_VI[it.sentiment] : null].filter(Boolean).join(" · ")}</div>
                  </td>
                  <td className="num whitespace-nowrap px-2.5 py-2">
                    <span className={it.sla_breached ? "font-medium text-red-600 dark:text-red-400" : ""}>{fmtHours(it.waiting_hours)}</span>
                    <span className="text-muted"> / {fmtHours(it.sla_hours)}</span>
                  </td>
                  <td className="px-2.5 py-2">
                    <div className="flex items-center gap-2"><Meter value={it.score} max={100} /><span className="num">{it.score}</span></div>
                  </td>
                  <td className="num whitespace-nowrap px-2.5 py-2">
                    {pct(it.satisfaction.probability)}
                    <span className="text-[11px] text-muted"> · chậm 24h: {pct(it.satisfaction.if_delayed_24h)}</span>
                  </td>
                  <td className="px-2.5 py-2 text-muted">{it.reasons.join(", ")}</td>
                </tr>
                {open === it.id && (
                  <tr className="border-b border-rule bg-[var(--panel)]/40">
                    <td colSpan={7} className="px-3.5 py-3">
                      <div className="grid gap-4 md:grid-cols-3">
                        <div>
                          <div className="mb-1 text-[11.5px] font-medium text-muted">Thành phần điểm ưu tiên</div>
                          <ul className="space-y-1">
                            {Object.entries(it.factors).map(([k, v]) => (
                              <li key={k} className="grid grid-cols-[150px_1fr_auto] items-center gap-2">
                                <span>{d.factor_labels[k]}</span><Meter value={v} width="w-full" /><span className="num text-[11px] text-muted">{Math.round(v * 100)}</span>
                              </li>
                            ))}
                          </ul>
                        </div>
                        <div>
                          <div className="mb-1 text-[11.5px] font-medium text-muted">Yếu tố ảnh hưởng hài lòng</div>
                          <ul className="space-y-0.5">
                            {it.satisfaction.factors.map((f) => (
                              <li key={f.feature} className="flex justify-between gap-2">
                                <span>{f.label}</span>
                                <span className={`num ${f.effect < 0 ? "text-red-600 dark:text-red-400" : "text-emerald-700 dark:text-emerald-400"}`}>{f.effect > 0 ? "+" : ""}{f.effect.toFixed(2)}</span>
                              </li>
                            ))}
                          </ul>
                        </div>
                        <div>
                          <div className="mb-1 text-[11.5px] font-medium text-muted">Đề xuất</div>
                          <p>{it.recommendation}</p>
                          {it.journey_status && <div className="mt-1.5"><Badge tone={JOURNEY_STATUS[it.journey_status].tone}>Hội thoại: {JOURNEY_STATUS[it.journey_status].label}</Badge></div>}
                        </div>
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const fmtHours = (h: number) => (h < 1 ? `${Math.round(h * 60)} phút` : h < 48 ? `${h.toFixed(h < 10 ? 1 : 0)} giờ` : `${Math.round(h / 24)} ngày`);

function ClvView() {
  const [d, setD] = useState<ValueOverview | null | undefined>(undefined);
  useEffect(() => {
    api.customerValue().then(setD).catch(() => setD(null));
  }, []);
  if (d === undefined) return <div className="space-y-2 p-4">{[0, 1].map((i) => <div key={i} className="skeleton h-16" />)}</div>;
  if (!d || !d.totals.customers) return <Empty>Chưa có khách hàng.</Empty>;
  const maxSeg = Math.max(1, ...d.segments.map((s) => s.clv));
  return (
    <div className="space-y-4 p-4">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <Stat label="Khách / đã mua" value={`${d.totals.customers} / ${d.totals.buyers}`} />
        <Stat label="Doanh thu (sau hoàn)" value={shortVnd(d.totals.revenue)} />
        <Stat label="Kỳ vọng 12 tháng tới" value={shortVnd(d.totals.predicted_value)} />
        <Stat label="Giá trị kỳ vọng đang rủi ro" value={shortVnd(d.totals.at_risk_predicted_value)} hint={`${d.totals.at_risk_customers} khách nguy cơ rời bỏ`} />
      </div>
      <div>
        <div className="mb-1.5 text-[12px] font-medium text-muted">Phân khúc (tổng CLV)</div>
        <ul className="space-y-1.5 text-[12.5px]">
          {d.segments.map((s) => (
            <li key={s.segment} className="grid grid-cols-[130px_1fr_auto] items-center gap-2">
              <span>{s.label} <span className="num text-muted">({s.customers})</span></span>
              <Meter value={s.clv} max={maxSeg} width="w-full" tone="var(--viz-1)" />
              <span className="num text-[11.5px]">{shortVnd(s.clv)}</span>
            </li>
          ))}
        </ul>
      </div>
      <div className="scroll-thin overflow-x-auto">
        <table className="w-full text-[12.5px]">
          <thead>
            <tr className="panel border-b border-rule text-left text-[11.5px] text-muted">
              {["Khách", "Phân khúc", "Đơn", "Đã mua", "Kỳ vọng 12th", "CLV", "Còn hoạt động", "Rủi ro rời bỏ", "RFM"].map((h) => <th key={h} className="whitespace-nowrap px-2.5 py-1.5 font-medium">{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {d.customers.map((c) => (
              <tr key={c.customer_id} className="border-b border-rule last:border-0">
                <td className="px-2.5 py-1.5"><div className="font-medium">{c.name}</div><div className="num text-[11px] text-muted">{c.customer_id}</div></td>
                <td className="px-2.5 py-1.5"><Badge tone={c.segment === "at_risk" ? "red" : c.segment === "vip" ? "blue" : "slate"}>{c.segment_label}</Badge></td>
                <td className="num px-2.5 py-1.5">{c.orders}</td>
                <td className="num px-2.5 py-1.5">{shortVnd(c.revenue)}</td>
                <td className="num px-2.5 py-1.5">{shortVnd(c.predicted_value)}</td>
                <td className="num px-2.5 py-1.5 font-medium">{shortVnd(c.clv)}</td>
                <td className="num px-2.5 py-1.5">{pct(c.p_alive)}</td>
                <td className="px-2.5 py-1.5"><div className="flex items-center gap-2"><Meter value={c.churn_risk} tone="var(--viz-2)" /><span className="num text-[11.5px]">{pct(c.churn_risk)}</span></div></td>
                <td className="num px-2.5 py-1.5 text-muted">{c.rfm ? `${c.rfm.r}${c.rfm.f}${c.rfm.m}` : "–"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-[11.5px] text-muted">{d.method}</p>
    </div>
  );
}

function ForecastView() {
  const [weeks, setWeeks] = useState<"8" | "12" | "26">("12");
  const [d, setD] = useState<Forecast | null | undefined>(undefined);
  useEffect(() => {
    setD(undefined);
    api.forecast(Number(weeks)).then(setD).catch(() => setD(null));
  }, [weeks]);
  return (
    <div className="space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-[12px] text-muted">Thực tế theo tuần (nét liền), dự báo 4 tuần tới (nét đứt) kèm khoảng tin cậy ~95%. Làm trơn Holt (mức + xu hướng).</div>
        <Segmented value={weeks} onChange={setWeeks} options={[{ key: "8", label: "8 tuần" }, { key: "12", label: "12 tuần" }, { key: "26", label: "26 tuần" }]} />
      </div>
      {d === undefined ? (
        <div className="grid gap-3 md:grid-cols-2">{[0, 1, 2, 3].map((i) => <div key={i} className="skeleton h-40" />)}</div>
      ) : !d ? (
        <Empty>Không tải được dự báo.</Empty>
      ) : (
        <>
        {!d.reliable && (
          <p className="rounded-[6px] border border-rule bg-[var(--panel)] px-3 py-2 text-[12.5px]">
            Mới có {d.history_weeks} tuần dữ liệu, cần ít nhất {d.min_weeks} tuần để dự báo xu hướng. Biểu đồ bên dưới chỉ hiện số liệu thực tế.
          </p>
        )}
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {Object.entries(METRIC_VI).map(([key, meta]) => {
            const m = d.metrics[key];
            if (!m) return null;
            const fmt = (n: number) => (meta.money ? shortVnd(Math.round(n)) : Math.round(n * 10) / 10 + "");
            const bad = meta.badWhenUp ? m.direction === "up" : m.direction === "down";
            return (
              <div key={key} className="rounded-[6px] border border-rule p-3">
                <div className="flex items-baseline justify-between gap-2">
                  <div className="text-[12.5px] font-medium">{meta.label}</div>
                  <Badge tone={m.direction === "flat" ? "slate" : bad ? "red" : "green"}>
                    {m.direction === "up" ? "Xu hướng tăng" : m.direction === "down" ? "Xu hướng giảm" : "Đi ngang"}
                  </Badge>
                </div>
                <div className="num mt-0.5 text-[11.5px] text-muted">
                  4 tuần gần nhất: {fmt(m.last_4w)}{m.change_4w != null ? ` (${m.change_4w >= 0 ? "+" : ""}${pct(m.change_4w)} so với 4 tuần trước)` : ""}
                  {m.forecast.length > 0 && <>{" · "}tuần tới ~{fmt(m.forecast[0])}</>}
                </div>
                <ForecastChart weeks={d.weeks} future={d.future_weeks} actual={m.actual} forecast={m.forecast} lower={m.lower} upper={m.upper} format={fmt} />
              </div>
            );
          })}
        </div>
        </>
      )}
    </div>
  );
}
