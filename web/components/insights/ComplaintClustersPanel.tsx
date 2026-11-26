"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Empty, Segmented, Toolbar } from "@/components/ops/common";
import { Sparkbars, Stat } from "@/components/insights/charts";
import { api, fmtTime } from "@/lib/api";
import type { ClusterStatus, ComplaintsOut } from "@/lib/insights";
import { CLUSTER_STATUS } from "@/lib/insights";

// Gom cụm khiếu nại theo nội dung (TF-IDF cục bộ, không tốn quota), so kỳ gần nhất với kỳ nền để tìm chủ đề mới / đang tăng.

const SOURCE_VI: Record<string, string> = { chat: "Chat", ticket: "Phiếu", refund: "Hoàn tiền", case: "Ca", feedback: "👎" };

export function ComplaintClustersPanel() {
  const [days, setDays] = useState<"30" | "60" | "90">("60");
  const [d, setD] = useState<ComplaintsOut | null | undefined>(undefined);
  const [filter, setFilter] = useState<"all" | "hot">("all");

  useEffect(() => {
    setD(undefined);
    api.complaintClusters(Number(days)).then(setD).catch(() => setD(null));
  }, [days]);

  const clusters = (d?.clusters ?? []).filter((c) => filter === "all" || c.status === "rising" || c.status === "new");
  const recentFrom = d ? Number(days) + 1 - d.recent_days : undefined;
  return (
    <div>
      <Toolbar title="Cụm khiếu nại & xu hướng" hint="Tự gom khiếu nại có nội dung giống nhau, so kỳ gần nhất với kỳ trước để phát hiện vấn đề mới hoặc đang tăng">
        <Segmented value={filter} onChange={setFilter} options={[{ key: "all", label: "Tất cả" }, { key: "hot", label: "Mới / đang tăng" }]} />
        <Segmented value={days} onChange={setDays} options={[{ key: "30", label: "30 ngày" }, { key: "60", label: "60 ngày" }, { key: "90", label: "90 ngày" }]} />
      </Toolbar>
      {d === undefined ? (
        <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-20" />)}</div>
      ) : !d || !d.documents ? (
        <Empty>Chưa có khiếu nại nào trong khoảng này (lượt chat khiếu nại / hoàn tiền / kỹ thuật, phiếu, ca, đánh giá 👎).</Empty>
      ) : (
        <div className="space-y-4 p-4">
          <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
            <Stat label="Khiếu nại đã phân tích" value={d.documents} />
            {(["rising", "new", "stable", "declining"] as ClusterStatus[]).map((s) => (
              <Stat key={s} label={`Cụm ${CLUSTER_STATUS[s].label.toLowerCase()}`} value={d.status_count?.[s] ?? 0} />
            ))}
          </div>
          {d.emerging_terms.length > 0 && (
            <div>
              <div className="mb-1 text-[12px] font-medium text-muted">Cụm từ bùng phát {d.recent_days} ngày qua</div>
              <div className="flex flex-wrap gap-1.5">
                {d.emerging_terms.map((t) => (
                  <span key={t.term} title={`${t.recent} khiếu nại gần đây, ${t.baseline} trong ${d.baseline_days} ngày trước · z=${t.z}`}
                    className="inline-flex items-center gap-1.5 rounded-[4px] border border-rule px-2 py-0.5 text-[12px]">
                    <span className={`size-1.5 rounded-full ${t.status === "new" ? "bg-amber-500" : "bg-red-500"}`} />
                    {t.term} <span className="num text-muted">{t.recent}</span>
                  </span>
                ))}
              </div>
            </div>
          )}
          {clusters.length === 0 ? (
            <Empty>Không có cụm nào mới hoặc đang tăng.</Empty>
          ) : (
            <ul className="space-y-3">
              {clusters.map((c) => (
                <li key={c.id} className="card p-3.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone={CLUSTER_STATUS[c.status].tone}>{CLUSTER_STATUS[c.status].label}</Badge>
                    <span className="text-[13.5px] font-semibold">{c.label.join(" · ")}</span>
                    <span className="num text-[11.5px] text-muted">{c.size} khiếu nại · {c.customers} khách</span>
                    <span className="ml-auto flex items-center gap-3">
                      <span className="num text-right text-[11.5px] text-muted">
                        {d.recent_days} ngày qua: <span className="font-medium text-[var(--ink)]">{c.recent}</span> (kỳ vọng {c.expected})
                      </span>
                      <Sparkbars data={c.daily} start={d.start} highlightFrom={recentFrom} />
                    </span>
                  </div>
                  <div className="mt-2 grid gap-3 md:grid-cols-[minmax(0,1fr)_220px]">
                    <ul className="space-y-1">
                      {c.examples.map((e) => (
                        <li key={e.id} className="flex gap-2 text-[12.5px]">
                          <span className="mt-[7px] size-1 shrink-0 rounded-full bg-[var(--rule-strong)]" />
                          <span className="min-w-0">“{e.text}” <span className="num text-[11px] text-muted">· {SOURCE_VI[e.source] ?? e.source} {e.id} · {fmtTime(e.at)}</span></span>
                        </li>
                      ))}
                    </ul>
                    <div className="space-y-1.5 text-[12px]">
                      {c.products.length > 0 && (
                        <div><span className="text-muted">Sản phẩm: </span>{c.products.map((p) => `${p.name} (${p.count})`).join(", ")}</div>
                      )}
                      <div><span className="text-muted">Nguồn: </span>{Object.entries(c.sources).map(([k, n]) => `${SOURCE_VI[k] ?? k} ${n}`).join(", ")}</div>
                      <div className="num text-muted">Lần đầu {fmtTime(c.first_seen)} · gần nhất {fmtTime(c.last_seen)}</div>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}
          <p className="text-[11.5px] text-muted">
            Cột cam trong biểu đồ nhỏ là {d.recent_days} ngày gần nhất. “Đang tăng”: vượt mức kỳ vọng từ {d.baseline_days} ngày trước đó (z ≥ 2, ít nhất 3 khiếu nại).
            “Mới”: chưa từng xuất hiện trước kỳ gần nhất.
          </p>
        </div>
      )}
    </div>
  );
}
