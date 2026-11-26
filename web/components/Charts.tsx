"use client";

import { useState } from "react";

// Biểu đồ thuần HTML/CSS (không thư viện): cột chồng theo ngày + thanh ngang xếp hạng.
// Quy ước: nét mảnh, đầu cột bo 4px, khe 2px giữa các đoạn, lưới mờ, tooltip khi rê chuột, chữ dùng màu chữ (không dùng màu series).

function niceMax(v: number) {
  if (v <= 4) return 4;
  const mag = 10 ** Math.floor(Math.log10(v));
  const n = v / mag;
  return (n <= 2 ? 2 : n <= 5 ? 5 : 10) * mag;
}

const dayLabel = (iso: string) => {
  const d = new Date(iso + "T00:00:00");
  return d.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" });
};

export function DailyStackedBars({ data }: { data: { date: string; turns: number; escalations: number }[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const max = niceMax(Math.max(1, ...data.map((d) => d.turns)));
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => Math.round(max * f));
  const H = 180;

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-4 text-xs text-muted" role="list" aria-label="Chú thích">
          <span role="listitem" className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-sm" style={{ background: "var(--viz-1)" }} /> Bot tự xử lý
          </span>
          <span role="listitem" className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-sm" style={{ background: "var(--viz-2)" }} /> Chuyển nhân viên
          </span>
        </div>
        <button onClick={() => setTable((t) => !t)} className="text-xs font-medium text-brand-600 hover:underline">
          {table ? "Xem biểu đồ" : "Xem dạng bảng"}
        </button>
      </div>

      {table ? (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left">
              <th className="py-2 text-[12px] font-medium text-muted">Ngày</th>
              <th className="py-2 text-right text-[12px] font-medium text-muted">Lượt chat</th>
              <th className="py-2 text-right text-[12px] font-medium text-muted">Chuyển nhân viên</th>
            </tr>
          </thead>
          <tbody>
            {data.map((d) => (
              <tr key={d.date} className="border-t border-rule">
                <td className="py-1.5">{dayLabel(d.date)}</td>
                <td className="py-1.5 text-right tabular-nums">{d.turns}</td>
                <td className="py-1.5 text-right tabular-nums">{d.escalations}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="flex gap-2">
          {/* trục y */}
          <div className="relative w-7 shrink-0 text-right text-[11px] tabular-nums text-muted" style={{ height: H }}>
            {ticks.map((t) => (
              <span key={t} className="absolute right-0" style={{ bottom: `${(t / max) * 100}%`, transform: "translateY(50%)" }}>
                {t}
              </span>
            ))}
          </div>
          <div className="min-w-0 flex-1">
            <div className="relative" style={{ height: H }}>
              {ticks.map((t) => (
                <div key={t} className="absolute inset-x-0 border-t" style={{ bottom: `${(t / max) * 100}%`, borderColor: "var(--viz-grid)" }} />
              ))}
              <div className="absolute inset-0 flex items-end gap-[6%] px-[3%]">
                {data.map((d, i) => {
                  const bot = d.turns - d.escalations;
                  const hBot = (bot / max) * 100;
                  const hEsc = (d.escalations / max) * 100;
                  const active = hover === i;
                  return (
                    <div
                      key={d.date}
                      className="relative flex h-full flex-1 cursor-default flex-col justify-end"
                      onMouseEnter={() => setHover(i)}
                      onMouseLeave={() => setHover(null)}
                      tabIndex={0}
                      onFocus={() => setHover(i)}
                      onBlur={() => setHover(null)}
                      aria-label={`${dayLabel(d.date)}: ${d.turns} lượt, ${d.escalations} chuyển nhân viên`}
                    >
                      {/* vùng rê chuột rộng hơn cột */}
                      <div className={`absolute inset-y-0 -inset-x-1 rounded-md transition-colors ${active ? "bg-slate-500/[0.07]" : ""}`} />
                      <div
                        className="relative mx-auto flex w-full max-w-9 origin-bottom flex-col justify-end"
                        style={{ height: `${hBot + hEsc}%`, animation: `grow-up 0.7s cubic-bezier(0.22,1,0.36,1) ${i * 60}ms both` }}
                      >
                        {d.escalations > 0 && (
                          <div
                            className="rounded-t-[4px]"
                            style={{
                              height: `${(hEsc / (hBot + hEsc)) * 100}%`,
                              background: "var(--viz-2)",
                              borderBottom: bot > 0 ? "2px solid var(--viz-gap)" : undefined,
                            }}
                          />
                        )}
                        {bot > 0 && (
                          <div
                            className={d.escalations > 0 ? "" : "rounded-t-[4px]"}
                            style={{ height: `${(hBot / (hBot + hEsc)) * 100}%`, background: "var(--viz-1)" }}
                          />
                        )}
                      </div>
                      {active && (
                        <div className="pointer-events-none absolute bottom-full left-1/2 z-10 mb-2 w-max -translate-x-1/2 rounded-[6px] border border-rule bg-[var(--surface)] px-2.5 py-1.5 text-[12px] text-[var(--ink)] animate-pop-in [animation-duration:100ms]">
                          <div className="font-semibold">{dayLabel(d.date)}</div>
                          <div className="mt-1 flex items-center gap-1.5">
                            <span className="size-2 rounded-sm" style={{ background: "var(--viz-1)" }} /> Bot tự xử lý: <b className="tabular-nums">{bot}</b>
                          </div>
                          <div className="flex items-center gap-1.5">
                            <span className="size-2 rounded-sm" style={{ background: "var(--viz-2)" }} /> Chuyển nhân viên:{" "}
                            <b className="tabular-nums">{d.escalations}</b>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
            <div className="mt-2 flex gap-[6%] px-[3%] text-center text-[11px] text-muted">
              {data.map((d) => (
                <span key={d.date} className="flex-1 truncate">
                  {dayLabel(d.date)}
                </span>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export function RankBars({ items, labels = {}, empty = "Chưa có dữ liệu" }: { items: { name: string; count: number }[]; labels?: Record<string, string>; empty?: string }) {
  const [hover, setHover] = useState<string | null>(null);
  if (items.length === 0) return <div className="py-8 text-center text-sm text-muted">{empty}</div>;
  const max = Math.max(...items.map((i) => i.count));
  const total = items.reduce((a, i) => a + i.count, 0);
  return (
    <ul className="space-y-2.5">
      {items.slice(0, 8).map((it, i) => (
        <li
          key={it.name}
          className="group"
          onMouseEnter={() => setHover(it.name)}
          onMouseLeave={() => setHover(null)}
          title={`${labels[it.name] ?? it.name}: ${it.count} (${Math.round((it.count / total) * 100)}%)`}
        >
          <div className="mb-1 flex items-baseline justify-between gap-2 text-sm">
            <span className="truncate ">{labels[it.name] ?? it.name}</span>
            <span className="shrink-0 tabular-nums text-muted">
              {it.count}
              <span className={`ml-1.5 text-xs transition-opacity ${hover === it.name ? "opacity-100" : "opacity-0"}`}>
                {Math.round((it.count / total) * 100)}%
              </span>
            </span>
          </div>
          <div className="h-2 rounded-full bg-slate-500/10">
            <div
              className="h-full origin-left rounded-full transition-[filter] group-hover:brightness-110"
              style={{
                width: `${Math.max(2, (it.count / max) * 100)}%`,
                background: "var(--viz-1)",
                animation: `grow-right 0.7s cubic-bezier(0.22,1,0.36,1) ${i * 60}ms both`,
              }}
            />
          </div>
        </li>
      ))}
    </ul>
  );
}
