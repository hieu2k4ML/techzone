"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { DailyStackedBars, RankBars } from "@/components/Charts";
import { AnimatedNumber } from "@/components/ui";
import { api, ApiError, fmtTime } from "@/lib/api";
import type { Analytics } from "@/lib/types";

const INTENT_LABEL: Record<string, string> = {
  order_status: "Tra cứu đơn",
  product_info: "Hỏi sản phẩm",
  tech_support: "Hỗ trợ kỹ thuật",
  refund: "Hoàn tiền / đổi trả",
  policy_faq: "Chính sách / FAQ",
  complaint: "Khiếu nại",
  chitchat: "Chào hỏi",
  other: "Khác",
  web_guide: "Hướng dẫn dùng web",
};
const AGENT_LABEL: Record<string, string> = { order: "Order", product: "Product", tech: "Tech", refund: "Refund", rag: "RAG (tri thức)", guide: "Hướng dẫn website" };
const CHANNEL_LABEL: Record<string, string> = { web: "Web chat", telegram: "Telegram" };
const RANGES = [7, 14, 30];

export function AnalyticsPanel() {
  const [days, setDays] = useState(7);
  const [data, setData] = useState<Analytics | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .analytics(days)
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((e: ApiError) => setError(e.message));
  }, [days]);

  useEffect(() => {
    setData(null);
    load();
    const id = setInterval(load, 30_000);
    return () => clearInterval(id);
  }, [load]);

  const t = data?.totals;
  const pct = (v: number) => `${Math.round(v * 100)}%`;

  return (
    <div className="space-y-6 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-[12.5px] text-muted">Số liệu {days} ngày gần nhất · tự cập nhật mỗi 30 giây</div>
        <div className="flex rounded-[6px] border border-rule p-0.5 text-[12.5px]">
          {RANGES.map((r) => (
            <button
              key={r}
              onClick={() => setDays(r)}
              aria-pressed={r === days}
              className={`rounded-[4px] px-2.5 py-1 font-medium transition-colors ${
                r === days ? "bg-[var(--panel)] text-[var(--ink)]" : "text-muted hover:text-[var(--ink)]"
              }`}
            >
              {r} ngày
            </button>
          ))}
        </div>
      </div>
      {error && <Badge tone="red">{error}</Badge>}

      <div className="grid grid-cols-2 overflow-hidden rounded-[6px] border border-rule lg:grid-cols-6">
        <Kpi label="Lượt chat" value={t?.turns} sub={t ? `${t.conversations} khách` : undefined} />
        <Kpi
          label="Bot tự xử lý"
          value={t ? Math.round((1 - t.escalation_rate) * 100) : undefined}
          suffix="%"
          sub={t ? `${t.escalations} lượt chuyển nhân viên` : undefined}
          placeholder={t && t.turns === 0 ? "Chưa có" : undefined}
        />
        <Kpi
          label="Khách hài lòng"
          value={t?.csat == null ? undefined : Math.round(t.csat * 100)}
          suffix="%"
          sub={t ? `👍 ${t.feedback_up} · 👎 ${t.feedback_down}` : undefined}
          placeholder={t && t.csat == null ? "Chưa có" : undefined}
        />
        <Kpi
          label="Thời gian trả lời TB"
          value={t ? Math.round(t.avg_latency_ms / 100) / 10 : undefined}
          suffix="s"
          decimals
          mono
          sub={t && t.turns ? `p95: ${(t.p95_latency_ms / 1000).toFixed(1)}s` : undefined}
          placeholder={t && t.turns === 0 ? "Chưa có" : undefined}
        />
        <Kpi label="Lượt lỗi hệ thống" value={t?.failures} sub={t && t.turns ? `${pct(t.failures / t.turns)} số lượt` : undefined} warn={!!t && t.failures > 0} />
        <Kpi
          label="Trả lời từ cache"
          value={t ? Math.round((t.cache_hit_rate ?? 0) * 100) : undefined}
          suffix="%"
          sub={t ? `${t.cache_hits ?? 0} lượt không gọi agent` : undefined}
          placeholder={t && t.turns === 0 ? "Chưa có" : undefined}
        />
      </div>

      {/* Hàng 1: biểu đồ chính rộng, xếp hạng chủ đề hẹp */}
      <div className="grid gap-6 lg:grid-cols-[1.7fr_1fr]">
        <section>
          <h3 className="section-head mb-3">Lượt chat theo ngày</h3>
          {data ? <DailyStackedBars data={data.daily} /> : <div className="skeleton h-52" />}
        </section>
        <section>
          <h3 className="section-head mb-3">Khách hỏi về gì</h3>
          {data ? <RankBars items={data.intents} labels={INTENT_LABEL} /> : <div className="skeleton h-52" />}
        </section>
      </div>

      {/* Hàng 2: cột hẹp gộp 2 bảng xếp hạng nhỏ, cột rộng cho phản hồi tiêu cực (đọc nhiều chữ) */}
      <div className="grid gap-6 lg:grid-cols-[1fr_1.7fr]">
        <div className="space-y-6">
          <section>
            <h3 className="section-head mb-3">Agent được gọi</h3>
            {data ? <RankBars items={data.agents} labels={AGENT_LABEL} /> : <div className="skeleton h-32" />}
          </section>
          <section>
            <h3 className="section-head mb-3">Kênh</h3>
            {data ? <RankBars items={data.channels} labels={CHANNEL_LABEL} /> : <div className="skeleton h-24" />}
          </section>
        </div>
        <section>
          <h3 className="section-head mb-3">Đánh giá 👎 gần đây</h3>
          {!data ? (
            <div className="skeleton h-32" />
          ) : data.recent_negative.length === 0 ? (
            <div className="py-6 text-[13px] text-muted">Chưa có đánh giá chưa tốt.</div>
          ) : (
            <ul className="scroll-thin max-h-80 overflow-y-auto">
              {data.recent_negative.map((n) => (
                <li key={n.turn_id} className="border-b border-rule py-2.5 text-[13px] last:border-0">
                  <div className="flex items-center justify-between gap-2 num text-[11px] text-muted">
                    <span className="truncate">{n.user_id}</span>
                    <span className="shrink-0">{fmtTime(n.created_at)}</span>
                  </div>
                  <div className="mt-0.5">{n.comment || <span className="text-muted">(không có bình luận)</span>}</div>
                  {n.intents.length > 0 && <div className="mt-1 text-xs text-muted">{n.intents.map((i) => INTENT_LABEL[i] ?? i).join(", ")}</div>}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}

function Kpi({
  label,
  value,
  suffix = "",
  sub,
  decimals,
  warn,
  placeholder,
  mono,
}: {
  label: string;
  value?: number;
  suffix?: string;
  sub?: string;
  decimals?: boolean;
  warn?: boolean;
  placeholder?: string;
  mono?: boolean;
}) {
  return (
    <div className="border-rule px-4 py-3 max-lg:border-b max-lg:odd:border-r lg:border-l lg:first:border-l-0">
      <div className="flex items-center gap-1.5 text-[12px] text-muted">
        {warn && <span className="size-1.5 rounded-full bg-red-500" />}
        {label}
      </div>
      <div className={`mt-1 text-[22px] font-semibold tracking-[-0.01em] ${mono ? "num" : "tabular-nums"}`}>
        {placeholder ? (
          <span className="text-[15px] font-normal text-muted">{placeholder}</span>
        ) : value === undefined ? (
          <span className="skeleton inline-block h-7 w-14 align-middle" />
        ) : decimals ? (
          `${mono ? value.toFixed(1) : value.toLocaleString("vi-VN")}${suffix}`
        ) : (
          <>
            <AnimatedNumber value={value} />
            {suffix}
          </>
        )}
      </div>
      {sub && <div className={`mt-0.5 truncate text-[11.5px] text-muted ${mono ? "num" : ""}`}>{sub}</div>}
    </div>
  );
}
