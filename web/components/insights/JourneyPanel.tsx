"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Empty, Segmented, Toolbar } from "@/components/ops/common";
import { Meter, Stat } from "@/components/insights/charts";
import { Modal } from "@/components/ui";
import { api, fmtTime } from "@/lib/api";
import type { JourneyDetail, JourneyOverview, ShiftKind } from "@/lib/insights";
import { JOURNEY_STATUS, pct, SENTIMENT_VI, SHIFT_VI } from "@/lib/insights";

// Theo dõi sự thay đổi ý định: mỗi lượt chat có intent + cảm xúc; mỗi lần ý định chính đổi là một chuyển dịch
// (leo thang / hạ nhiệt / đổi chủ đề). Danh sách hội thoại đưa ca đang leo thang lên đầu để nhân viên vào kịp.

const SHIFT_TONE: Record<ShiftKind, "red" | "green" | "slate"> = { escalation: "red", de_escalation: "green", topic_change: "slate" };
const SENT_DOT: Record<string, string> = { angry: "bg-red-500", negative: "bg-amber-500", neutral: "bg-slate-400", positive: "bg-emerald-500" };

export function JourneyPanel() {
  const [days, setDays] = useState<"7" | "30" | "90">("30");
  const [data, setData] = useState<JourneyOverview | null | undefined>(undefined);
  const [open, setOpen] = useState<string | null>(null);

  useEffect(() => {
    setData(undefined);
    api.journeys(Number(days)).then(setData).catch(() => setData(null));
  }, [days]);

  const L = (i: string) => data?.labels[i] ?? i;
  return (
    <div>
      <Toolbar title="Hành trình ý định" hint="Ý định và cảm xúc của khách thay đổi thế nào qua từng lượt chat; ca đang leo thang được đưa lên đầu">
        <Segmented value={days} onChange={setDays} options={[{ key: "7", label: "7 ngày" }, { key: "30", label: "30 ngày" }, { key: "90", label: "90 ngày" }]} />
      </Toolbar>
      {data === undefined ? (
        <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-14" />)}</div>
      ) : !data || !data.conversations ? (
        <Empty>Chưa có lượt chat nào trong khoảng này.</Empty>
      ) : (
        <div className="space-y-5 p-4">
          <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
            <Stat label="Hội thoại" value={data.conversations} />
            {(["escalating", "cooling", "stable", "resolved"] as const).map((s) => (
              <Stat key={s} label={JOURNEY_STATUS[s].label} value={data.status[s] ?? 0}
                hint={s === "escalating" && data.avg_turns_to_escalation ? `leo thang sau ~${data.avg_turns_to_escalation} lượt` : undefined} />
            ))}
          </div>

          <div className="grid gap-5 lg:grid-cols-2">
            <div>
              <div className="mb-1.5 text-[12px] font-medium text-muted">Chuyển ý định phổ biến</div>
              {data.transitions.length === 0 ? (
                <div className="text-[12.5px] text-muted">Chưa có chuyển dịch ý định nào trong cùng một phiên chat.</div>
              ) : (
                <table className="w-full text-[12.5px]">
                  <tbody>
                    {data.transitions.slice(0, 8).map((t) => (
                      <tr key={t.from + t.to} className="border-b border-rule last:border-0">
                        <td className="py-1.5 pr-2">{L(t.from)} <span className="text-muted">→</span> {L(t.to)}</td>
                        <td className="py-1.5 pr-2"><Badge tone={SHIFT_TONE[t.kind]}>{SHIFT_VI[t.kind]}</Badge></td>
                        <td className="num py-1.5 text-right">{t.count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
            <div>
              <div className="mb-1.5 text-[12px] font-medium text-muted">Tỉ lệ leo thang theo ý định ban đầu</div>
              <ul className="space-y-1.5 text-[12.5px]">
                {data.escalation_by_start.map((r) => (
                  <li key={r.intent} className="grid grid-cols-[140px_1fr_auto] items-center gap-2">
                    <span className="truncate">{L(r.intent)}</span>
                    <Meter value={r.rate} width="w-full" tone="var(--viz-2)" />
                    <span className="num text-[11.5px] text-muted">{pct(r.rate)} · {r.escalated}/{r.conversations}</span>
                  </li>
                ))}
              </ul>
              {data.top_paths.length > 0 && (
                <>
                  <div className="mb-1 mt-4 text-[12px] font-medium text-muted">Đường đi ý định thường gặp</div>
                  <ul className="space-y-0.5 text-[12.5px]">
                    {data.top_paths.slice(0, 5).map((p) => (
                      <li key={p.path} className="flex justify-between gap-2">
                        <span className="truncate">{p.path.split(" → ").map(L).join(" → ")}</span>
                        <span className="num text-muted">{p.count}</span>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          </div>

          <div>
            <div className="mb-1.5 text-[12px] font-medium text-muted">Hội thoại (ưu tiên ca đang leo thang)</div>
            <div className="scroll-thin overflow-x-auto">
              <table className="w-full text-[12.5px]">
                <thead>
                  <tr className="panel border-b border-rule text-left text-[11.5px] text-muted">
                    {["Khách / hội thoại", "Trạng thái", "Đường đi ý định", "Cảm xúc", "Lượt", "Cuối lúc"].map((h) => <th key={h} className="whitespace-nowrap px-2.5 py-1.5 font-medium">{h}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {data.conversations_list.map((r) => (
                    <tr key={r.user_id} onClick={() => setOpen(r.user_id)} className="cursor-pointer border-b border-rule last:border-0 hover:bg-[var(--hover)]">
                      <td className="px-2.5 py-2">
                        <div className="font-medium">{r.customer_name ?? "Khách chưa xác thực"}</div>
                        <div className="num text-[11px] text-muted">{r.user_id}</div>
                      </td>
                      <td className="px-2.5 py-2"><Badge tone={JOURNEY_STATUS[r.status].tone}>{JOURNEY_STATUS[r.status].label}</Badge></td>
                      <td className="px-2.5 py-2">{r.path.length ? r.path.map(L).join(" → ") : <span className="text-muted">–</span>}</td>
                      <td className="whitespace-nowrap px-2.5 py-2">
                        {r.sentiment_start ? SENTIMENT_VI[r.sentiment_start] : "–"} <span className="text-muted">→</span> {r.sentiment_end ? SENTIMENT_VI[r.sentiment_end] : "–"}
                      </td>
                      <td className="num px-2.5 py-2">{r.turns}</td>
                      <td className="num whitespace-nowrap px-2.5 py-2 text-muted">{r.last_at ? fmtTime(r.last_at) : "–"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
      {open && <JourneyModal userId={open} labels={data?.labels ?? {}} onClose={() => setOpen(null)} />}
    </div>
  );
}

function JourneyModal({ userId, labels, onClose }: { userId: string; labels: Record<string, string>; onClose: () => void }) {
  const [j, setJ] = useState<JourneyDetail | null | undefined>(undefined);
  useEffect(() => {
    api.journey(userId).then(setJ).catch(() => setJ(null));
  }, [userId]);
  const L = (i: string | null) => (i ? labels[i] ?? i : "–");
  return (
    <Modal open onClose={onClose} title={`Hành trình · ${userId}`}>
      {j === undefined ? (
        <div className="skeleton h-40" />
      ) : !j ? (
        <div className="text-[13px] text-muted">Không tải được hành trình.</div>
      ) : (
        <div className="max-h-[70vh] space-y-3 overflow-y-auto pr-1">
          <div className="flex flex-wrap gap-1.5">
            <Badge tone={JOURNEY_STATUS[j.status].tone}>{JOURNEY_STATUS[j.status].label}</Badge>
            <Badge tone="slate">{j.turns} lượt · {j.sessions} phiên</Badge>
            <Badge tone="slate">{j.shift_count} lần đổi ý định</Badge>
          </div>
          <ol className="space-y-1.5 border-l border-rule pl-3">
            {j.timeline.map((t, i) => (
              <li key={t.turn_id} className="relative">
                <span className={`absolute -left-[16px] top-[6px] size-2 rounded-full ${SENT_DOT[t.sentiment ?? "neutral"] ?? "bg-slate-400"}`} title={SENTIMENT_VI[t.sentiment ?? ""] ?? ""} />
                {i > 0 && t.session !== j.timeline[i - 1].session && <div className="mb-1 text-[11px] text-muted">— phiên mới —</div>}
                {t.shift && (
                  <div className="mb-0.5 flex items-center gap-1.5 text-[11.5px]">
                    <Badge tone={SHIFT_TONE[t.shift.kind]}>{SHIFT_VI[t.shift.kind]}</Badge>
                    <span>{L(t.shift.from)} → {L(t.shift.to)}</span>
                  </div>
                )}
                <div className="text-[12.5px]">{t.question || <span className="text-muted">(không lưu nội dung)</span>}</div>
                <div className="num text-[11px] text-muted">
                  {t.at ? fmtTime(t.at) : ""} · {L(t.primary)} · {SENTIMENT_VI[t.sentiment ?? ""] ?? "–"}
                  {t.escalated ? " · chuyển nhân viên" : ""}{t.feedback ? ` · ${t.feedback === "up" ? "👍" : "👎"}` : ""}
                </div>
              </li>
            ))}
          </ol>
        </div>
      )}
    </Modal>
  );
}
