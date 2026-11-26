"use client";

import { useState } from "react";

// Biểu đồ nhỏ cho tab Phân tích khách hàng (SVG thuần, theo quy ước của Charts.tsx: nét mảnh, lưới mờ, tooltip khi rê chuột,
// chữ dùng màu chữ - màu series chỉ ở nét/khối).

const shortDate = (iso: string) => {
  const d = new Date(iso + "T00:00:00");
  return d.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" });
};

/** Cột nhỏ theo ngày (xu hướng của một cụm khiếu nại). Rê chuột xem ngày + số lượng. */
export function Sparkbars({ data, start, highlightFrom }: { data: number[]; start?: string; highlightFrom?: number }) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(1, ...data);
  const W = 160;
  const H = 32;
  const bw = W / data.length;
  const day = (i: number) => {
    if (!start) return `Ngày ${i + 1}`;
    const d = new Date(start + "T00:00:00");
    d.setDate(d.getDate() + i);
    return d.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" });
  };
  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-8 w-40" role="img" aria-label={`Số khiếu nại theo ngày, cao nhất ${max}`} onMouseLeave={() => setHover(null)}>
        <line x1={0} x2={W} y1={H - 0.5} y2={H - 0.5} stroke="var(--viz-grid)" />
        {data.map((v, i) => {
          const h = v ? Math.max(2, (v / max) * (H - 2)) : 0;
          const recent = highlightFrom != null && i >= highlightFrom;
          return (
            <g key={i} onMouseEnter={() => setHover(i)}>
              <rect x={i * bw} y={0} width={bw} height={H} fill="transparent" />
              {h > 0 && (
                <rect x={i * bw + 0.5} y={H - h} width={Math.max(1, bw - 1)} height={h} rx={Math.min(1.5, bw / 3)}
                  fill={recent ? "var(--viz-2)" : "var(--viz-1)"} opacity={hover === null || hover === i ? 1 : 0.5} />
              )}
            </g>
          );
        })}
      </svg>
      {hover !== null && (
        <div className="pointer-events-none absolute -top-7 left-1/2 z-10 -translate-x-1/2 whitespace-nowrap rounded-[4px] border border-rule bg-[var(--surface)] px-1.5 py-0.5 text-[11px] shadow-sm">
          {day(hover)}: <span className="num font-medium">{data[hover]}</span>
        </div>
      )}
    </div>
  );
}

/** Đường thực tế theo tuần + dự báo (nét đứt) + khoảng tin cậy ~95%. Một series, có crosshair + tooltip. */
export function ForecastChart({ weeks, future, actual, forecast, lower, upper, format = (n) => n.toLocaleString("vi-VN") }: {
  weeks: string[]; future: string[]; actual: number[]; forecast: number[]; lower: number[]; upper: number[]; format?: (n: number) => string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 320;
  const H = 120;
  const pad = { l: 4, r: 4, t: 8, b: 18 };
  const n = actual.length + forecast.length;
  const max = Math.max(1, ...actual, ...upper);
  const x = (i: number) => pad.l + (i / Math.max(1, n - 1)) * (W - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - v / max) * (H - pad.t - pad.b);
  const line = (pts: [number, number][]) => pts.map(([a, b], i) => `${i ? "L" : "M"}${x(a).toFixed(1)},${y(b).toFixed(1)}`).join("");
  const last = actual.length - 1;
  const fc: [number, number][] = [[last, actual[last] ?? 0], ...forecast.map((v, i) => [last + 1 + i, v] as [number, number])];
  const hasFc = forecast.length > 0;
  const band = `${line([[last, actual[last] ?? 0], ...upper.map((v, i) => [last + 1 + i, v] as [number, number])])}` +
    [...lower.map((v, i) => [last + 1 + i, v] as [number, number])].reverse().map(([a, b]) => `L${x(a).toFixed(1)},${y(b).toFixed(1)}`).join("") +
    `L${x(last).toFixed(1)},${y(actual[last] ?? 0).toFixed(1)}Z`;
  const labels = [...weeks, ...future];
  const isFc = hover !== null && hover > last;
  const val = hover === null ? null : isFc ? forecast[hover - last - 1] : actual[hover];

  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-[120px] w-full" role="img" aria-label="Thực tế theo tuần và dự báo"
        onMouseLeave={() => setHover(null)}
        onMouseMove={(e) => {
          const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
          const px = ((e.clientX - r.left) / r.width) * W;
          setHover(Math.max(0, Math.min(n - 1, Math.round(((px - pad.l) / (W - pad.l - pad.r)) * (n - 1)))));
        }}>
        {[0, 0.5, 1].map((f) => (
          <line key={f} x1={pad.l} x2={W - pad.r} y1={y(max * f)} y2={y(max * f)} stroke="var(--viz-grid)" strokeDasharray={f ? "2 3" : undefined} />
        ))}
        {hasFc && <rect x={x(last)} y={pad.t} width={W - pad.r - x(last)} height={H - pad.t - pad.b} fill="var(--panel)" opacity={0.6} />}
        {hasFc && <path d={band} fill="var(--viz-1)" opacity={0.14} />}
        <path d={line(actual.map((v, i) => [i, v]))} fill="none" stroke="var(--viz-1)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        {hasFc && <path d={line(fc)} fill="none" stroke="var(--viz-1)" strokeWidth={2} strokeDasharray="4 3" strokeLinecap="round" />}
        {hover !== null && (
          <>
            <line x1={x(hover)} x2={x(hover)} y1={pad.t} y2={H - pad.b} stroke="var(--rule-strong)" />
            <circle cx={x(hover)} cy={y(val ?? 0)} r={4} fill="var(--viz-1)" stroke="var(--surface)" strokeWidth={2} />
          </>
        )}
        <text x={pad.l} y={H - 4} fontSize={9} fill="var(--muted)">{labels[0] ? shortDate(labels[0]) : ""}</text>
        {hasFc && <text x={x(last)} y={H - 4} fontSize={9} fill="var(--muted)" textAnchor="middle">nay</text>}
        <text x={W - pad.r} y={H - 4} fontSize={9} fill="var(--muted)" textAnchor="end">{labels[n - 1] ? shortDate(labels[n - 1]) : ""}</text>
      </svg>
      {hover !== null && val != null && (
        <div className="pointer-events-none absolute right-1 top-0 rounded-[4px] border border-rule bg-[var(--surface)] px-2 py-1 text-[11.5px] shadow-sm">
          <div className="text-muted">Tuần {shortDate(labels[hover])}{isFc ? " · dự báo" : ""}</div>
          <div className="num font-medium">{format(val)}</div>
          {isFc && (
            <div className="num text-[11px] text-muted">
              {format(lower[hover - last - 1])} – {format(upper[hover - last - 1])}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** Thanh đo 0..1 (điểm ưu tiên, xác suất). */
export function Meter({ value, max = 1, tone = "var(--active)", width = "w-16" }: { value: number; max?: number; tone?: string; width?: string }) {
  return (
    <div className={`h-1.5 ${width} overflow-hidden rounded-full bg-[var(--panel)]`}>
      <div className="h-full rounded-full" style={{ width: `${Math.max(0, Math.min(1, value / max)) * 100}%`, background: tone }} />
    </div>
  );
}

/** Ô số liệu lớn. */
export function Stat({ label, value, hint }: { label: string; value: React.ReactNode; hint?: React.ReactNode }) {
  return (
    <div className="rounded-[6px] border border-rule px-3 py-2.5">
      <div className="text-[11.5px] text-muted">{label}</div>
      <div className="num mt-0.5 text-[18px] font-semibold tracking-[-0.01em]">{value}</div>
      {hint && <div className="mt-0.5 text-[11.5px] text-muted">{hint}</div>}
    </div>
  );
}
