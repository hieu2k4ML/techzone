"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { useToast } from "@/components/ui";
import { api, ApiError, fmtTime } from "@/lib/api";
import type { OpsRun, RcaReport } from "@/lib/ops";
import { RCA_CATEGORY } from "@/lib/ops";
import { Empty, Segmented, Toolbar } from "./common";

// Root Cause Analysis: gom khiếu nại / sự cố từ mọi nguồn, nhóm theo nguyên nhân có thể (sản phẩm, vận chuyển, lỗi hệ thống AI,
// tri thức, chính sách...), so với kỳ trước, kèm bằng chứng và hành động đề xuất.

const KIND_VI: Record<string, string> = {
  refund: "Hoàn tiền", ticket_exchange: "Phiếu đổi", ticket_warranty: "Phiếu bảo hành", ticket_tech: "Phiếu kỹ thuật",
  ticket_handoff: "Chuyển nhân viên", case_blocked: "Ca không đủ điều kiện", negative_feedback: "Đánh giá 👎",
  bot_failure: "Bot lỗi", unanswered: "Bot chưa trả lời được", late_delivery: "Giao trễ",
};
const CONF: Record<string, { label: string; tone: "green" | "amber" | "slate" }> = {
  high: { label: "Tin cậy cao", tone: "green" },
  medium: { label: "Tin cậy vừa", tone: "amber" },
  low: { label: "Tin cậy thấp", tone: "slate" },
};

export function RootCausePanel() {
  const toast = useToast();
  const [run, setRun] = useState<(OpsRun & { result: RcaReport }) | null | undefined>(undefined);
  const [days, setDays] = useState<"7" | "14" | "30">("14");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.latestRca().then(setRun).catch(() => setRun(null));
  }, []);

  const analyze = async () => {
    setBusy(true);
    try {
      setRun(await api.runRca(Number(days)));
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Phân tích thất bại", "error");
    } finally {
      setBusy(false);
    }
  };

  const r = run?.result;
  return (
    <div>
      <Toolbar title="Nguyên nhân gốc rễ" hint="Gom phiếu, hoàn tiền, ca, đánh giá 👎, lỗi bot, giao trễ; nhóm theo nguyên nhân và so với kỳ trước">
        <Segmented value={days} onChange={setDays} options={[{ key: "7", label: "7 ngày" }, { key: "14", label: "14 ngày" }, { key: "30", label: "30 ngày" }]} />
        <button onClick={analyze} disabled={busy} className="btn-primary h-7 px-2.5 text-[12px]">
          {busy ? "Đang phân tích…" : "Phân tích ngay"}
        </button>
      </Toolbar>
      {run === undefined ? (
        <div className="space-y-2 p-4">{[0, 1].map((i) => <div key={i} className="skeleton h-16" />)}</div>
      ) : !r ? (
        <Empty>Chưa có báo cáo. Supervisor sẽ tự phân tích khi khiếu nại vượt ngưỡng, hoặc bấm “Phân tích ngay”.</Empty>
      ) : (
        <div className="space-y-4 p-4">
          <div className="rounded-[6px] border border-rule bg-[var(--panel)] px-3.5 py-3">
            <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-muted">
              <span>Tóm tắt ({r.summary_source === "llm" ? "AI viết" : "theo mẫu"})</span>
              <span>·</span>
              <span>{run.trigger === "manual" ? `Chạy tay bởi ${run.by}` : "Supervisor tự chạy"}: {run.reason}</span>
              <span className="num">· {fmtTime(run.started_at)}</span>
            </div>
            <p className="mt-1 text-[13.5px] leading-relaxed">{r.summary}</p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              <Badge tone="slate">
                {r.events} sự kiện / {r.window_days} ngày (kỳ trước {r.previous_events})
              </Badge>
              {Object.entries(r.by_kind).map(([k, n]) => (
                <Badge key={k} tone="slate">
                  {KIND_VI[k] ?? k}: {n}
                </Badge>
              ))}
            </div>
          </div>
          {r.causes.length === 0 ? (
            <Empty>Chưa đủ dữ liệu để kết luận nguyên nhân chung (mỗi nhóm cần ít nhất 2 sự kiện).</Empty>
          ) : (
            <ol className="space-y-3">
              {r.causes.map((c, i) => (
                <li key={`${c.category}:${c.key}`} className="card p-3.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="num text-[12px] text-muted">#{i + 1}</span>
                    <Badge tone="blue">{RCA_CATEGORY[c.category] ?? c.category}</Badge>
                    <span className="text-[13.5px] font-semibold">{c.title}</span>
                    <Badge tone={CONF[c.confidence].tone}>{CONF[c.confidence].label}</Badge>
                    {c.is_new ? (
                      <Badge tone="red">Mới xuất hiện</Badge>
                    ) : c.growth != null && c.growth > 0 ? (
                      <Badge tone="red">Tăng {Math.round(c.growth * 100)}%</Badge>
                    ) : null}
                    <span className="num ml-auto text-[11.5px] text-muted">điểm {c.score}</span>
                  </div>
                  <p className="mt-1.5 text-[13px]">{c.hypothesis}</p>
                  <div className="mt-2 grid gap-3 md:grid-cols-2">
                    <div>
                      <div className="mb-1 text-[11.5px] font-medium text-muted">Đề xuất</div>
                      <ul className="space-y-0.5 text-[12.5px]">
                        {c.recommendations.map((x) => (
                          <li key={x} className="flex gap-2">
                            <span className="mt-[7px] size-1 shrink-0 rounded-full bg-[var(--active)]" />
                            {x}
                          </li>
                        ))}
                      </ul>
                    </div>
                    <div>
                      <div className="mb-1 text-[11.5px] font-medium text-muted">
                        Bằng chứng ({c.count} sự kiện, {c.customers} khách)
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {c.evidence.map((e) => (
                          <span key={e.id} title={`${KIND_VI[e.kind] ?? e.kind} · ${e.at}`} className="num rounded-[4px] border border-rule px-1.5 py-0.5 text-[11px]">
                            {e.order_id || e.id}
                          </span>
                        ))}
                      </div>
                    </div>
                  </div>
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
    </div>
  );
}
