"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { useToast } from "@/components/ui";
import { api, ApiError, fmtTime } from "@/lib/api";
import type { KnowledgeGap } from "@/lib/ops";
import { Empty, Segmented, Toolbar } from "./common";

// Knowledge Gap Discovery: câu hỏi bot chưa trả lời được / bị 👎 / phải chuyển nhân viên, gom nhóm, đo độ phủ tài liệu
// và chỉ ra từ khoá tài liệu còn thiếu.

const SIGNAL_VI: Record<string, string> = { unanswered: "Bot chưa trả lời được", negative: "Bị 👎", escalated: "Phải chuyển nhân viên" };
const STATUS: Record<KnowledgeGap["status"], { label: string; tone: "blue" | "amber" | "green" | "slate" }> = {
  open: { label: "Mới", tone: "blue" },
  accepted: { label: "Đang bổ sung", tone: "amber" },
  resolved: { label: "Đã bổ sung", tone: "green" },
  dismissed: { label: "Bỏ qua", tone: "slate" },
};

type Filter = "open" | "all";

export function KnowledgeGapsPanel() {
  const toast = useToast();
  const [filter, setFilter] = useState<Filter>("open");
  const [rows, setRows] = useState<KnowledgeGap[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .gaps(filter === "open" ? "open,accepted" : undefined)
      .then(setRows)
      .catch((e: ApiError) => toast(e.message, "error"));
  }, [filter, toast]);

  useEffect(() => {
    setRows(null);
    load();
  }, [load]);

  const discover = async () => {
    setBusy(true);
    try {
      const run = await api.discoverGaps(30);
      toast(run.summary || "Đã tìm lỗ hổng");
      load();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thất bại", "error");
    } finally {
      setBusy(false);
    }
  };

  const setStatus = async (g: KnowledgeGap, status: KnowledgeGap["status"]) => {
    try {
      await api.setGapStatus(g.gap_id, status);
      load();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thất bại", "error");
    }
  };

  return (
    <div>
      <Toolbar title="Lỗ hổng tri thức" hint="Độ phủ đo bằng BM25 trên toàn bộ tài liệu (không gọi API); từ khoá thiếu = không có ở bất kỳ tài liệu nào">
        <Segmented value={filter} onChange={setFilter} options={[{ key: "open", label: "Cần xử lý" }, { key: "all", label: "Tất cả" }]} />
        <button onClick={discover} disabled={busy} className="btn-primary h-7 px-2.5 text-[12px]">
          {busy ? "Đang tìm…" : "Tìm lỗ hổng"}
        </button>
      </Toolbar>
      {!rows ? (
        <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-12" />)}</div>
      ) : rows.length === 0 ? (
        <Empty>Chưa phát hiện lỗ hổng tri thức nào.</Empty>
      ) : (
        <ul>
          {rows.map((g) => {
            const st = STATUS[g.status];
            const isOpen = open === g.gap_id;
            return (
              <li key={g.gap_id} className="border-b border-rule px-4 py-3 last:border-0">
                <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="num text-[12px] text-muted">{g.gap_id}</span>
                      <span className="text-[13.5px] font-semibold">“{g.title}”</span>
                      <Badge tone={st.tone}>{st.label}</Badge>
                      <span className="num text-[12px] text-muted">{g.count} lần</span>
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px]">
                      <span className="flex items-center gap-1.5">
                        <span className="text-muted">Độ phủ tài liệu</span>
                        <span className="h-1.5 w-16 overflow-hidden rounded-full bg-[var(--panel)]">
                          <span className={`block h-full rounded-full ${g.coverage < 0.5 ? "bg-red-500" : "bg-amber-500"}`} style={{ width: `${Math.round(g.coverage * 100)}%` }} />
                        </span>
                        <span className="num">{Math.round(g.coverage * 100)}%</span>
                      </span>
                      {Object.entries(g.signals).map(([k, n]) => (
                        <span key={k} className="text-muted">
                          {SIGNAL_VI[k] ?? k}: <span className="num">{n}</span>
                        </span>
                      ))}
                      {g.nearest_source && <span className="text-muted">Gần nhất: {g.nearest_source}</span>}
                    </div>
                    {g.missing_terms.length > 0 && (
                      <div className="mt-1.5 flex flex-wrap items-center gap-1">
                        <span className="text-[11.5px] text-muted">Từ khoá tài liệu chưa có:</span>
                        {g.missing_terms.map((t) => (
                          <span key={t} className="num rounded-[4px] border border-red-200 bg-red-50 px-1.5 py-px text-[11px] text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300">
                            {t}
                          </span>
                        ))}
                      </div>
                    )}
                    <p className="mt-1.5 text-[12.5px]">{g.suggestion}</p>
                    <button onClick={() => setOpen(isOpen ? null : g.gap_id)} className="mt-1 text-[12px] font-medium text-active hover:underline">
                      {isOpen ? "Ẩn câu hỏi" : `Xem ${g.examples.length} câu hỏi`}
                    </button>
                    {isOpen && (
                      <ul className="mt-1.5 space-y-1 border-l border-rule pl-3 text-[12.5px]">
                        {g.examples.map((e) => (
                          <li key={e.turn_id}>
                            “{e.question}” <span className="text-muted">· {e.signals.map((s) => SIGNAL_VI[s] ?? s).join(", ")}</span>
                            <span className="num text-[11px] text-muted"> · {fmtTime(e.at)}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                  {(g.status === "open" || g.status === "accepted") && (
                    <div className="flex shrink-0 gap-1.5">
                      {g.status === "open" && (
                        <button onClick={() => setStatus(g, "accepted")} className="btn-ghost h-7 px-2.5 text-[12px]">
                          Nhận xử lý
                        </button>
                      )}
                      <button onClick={() => setStatus(g, "resolved")} className="btn-primary h-7 px-2.5 text-[12px]">
                        Đã bổ sung
                      </button>
                      <button onClick={() => setStatus(g, "dismissed")} className="btn-ghost h-7 px-2.5 text-[12px]">
                        Bỏ qua
                      </button>
                    </div>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
