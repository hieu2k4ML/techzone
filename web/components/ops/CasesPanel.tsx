"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { useToast } from "@/components/ui";
import { api, ApiError, fmtTime } from "@/lib/api";
import type { Case } from "@/lib/ops";
import { ACTION_STATUS, CASE_STATUS, CASE_TYPE } from "@/lib/ops";
import { CfTable, Empty, Segmented, Toolbar } from "./common";

// Ca xử lý tự động (Autonomous Case Resolution): mỗi yêu cầu hoàn tiền / đổi / bảo hành / huỷ / đổi địa chỉ là một ca,
// kéo dài qua nhiều lượt chat, có bảng so sánh phương án (Counterfactual) và thao tác qua Action Gateway.

const OPTION_VI: Record<string, string> = {
  refund: "Hoàn tiền", exchange: "Đổi mới", warranty_repair: "Bảo hành", cancel: "Huỷ đơn", change_address: "Đổi địa chỉ",
  troubleshoot: "Khắc phục", refuse_delivery: "Từ chối nhận", receive_then_return: "Nhận rồi trả", keep: "Giữ nguyên",
};
const EVENT_VI: Record<string, string> = {
  opened: "Mở ca", info: "Khách cung cấp thông tin", need_info: "Hỏi thêm thông tin", verified: "Xác thực khách",
  verification_failed: "Chưa xác thực được", proposed: "Đề xuất phương án", action: "Gửi yêu cầu thao tác",
  executed: "Đã thực hiện", pending_approval: "Chờ phê duyệt", approval_executed: "Đã duyệt và thực hiện",
  approval_rejected: "Nhân viên từ chối", approval_blocked: "Bị chặn khi duyệt", not_eligible: "Không đủ điều kiện",
  advised: "Tư vấn phương án khác", superseded: "Khách đổi yêu cầu", not_delivered: "Đơn chưa giao",
};

type Filter = "open" | "all";

export function CasesPanel() {
  const toast = useToast();
  const [filter, setFilter] = useState<Filter>("open");
  const [rows, setRows] = useState<Case[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .cases(filter === "open" ? { status: "awaiting_customer,awaiting_approval" } : {})
      .then(setRows)
      .catch((e: ApiError) => toast(e.message, "error"));
  }, [filter, toast]);

  useEffect(() => {
    setRows(null);
    load();
    const id = setInterval(load, 10_000);
    return () => clearInterval(id);
  }, [load]);

  return (
    <div>
      <Toolbar title="Ca xử lý tự động" hint="Bot tự giải quyết yêu cầu từ đầu đến cuối: xác thực, so sánh phương án, chờ khách xác nhận, thực hiện qua Action Gateway">
        <Segmented value={filter} onChange={setFilter} options={[{ key: "open", label: "Đang mở" }, { key: "all", label: "Tất cả" }]} />
      </Toolbar>
      {!rows ? (
        <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-12" />)}</div>
      ) : rows.length === 0 ? (
        <Empty>{filter === "open" ? "Không có ca nào đang mở." : "Chưa có ca nào."}</Empty>
      ) : (
        <ul>
          {rows.map((c) => {
            const st = CASE_STATUS[c.status] ?? { label: c.status, tone: "slate" as const };
            const isOpen = open === c.case_id;
            return (
              <li key={c.case_id} className="border-b border-rule last:border-0">
                <button onClick={() => setOpen(isOpen ? null : c.case_id)} className="row-hover flex w-full flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3 text-left">
                  <span className="num text-[12px] font-medium">{c.case_id}</span>
                  <span className="text-[13px] font-semibold">{CASE_TYPE[c.type] ?? c.type}</span>
                  <Badge tone={st.tone} dot={c.status === "awaiting_approval"}>
                    {st.label}
                  </Badge>
                  <span className="num text-[12px]">{c.order_id ?? "—"}</span>
                  <span className="num text-[12px] text-muted">{c.user_id}</span>
                  {(c.chosen || c.proposed) && (
                    <span className="text-[12.5px]">
                      {c.chosen ? "Khách chọn" : "Đề xuất"}: <b className="font-medium">{OPTION_VI[c.chosen || c.proposed || ""] ?? c.chosen ?? c.proposed}</b>
                    </span>
                  )}
                  <span className="num ml-auto text-[12px] text-muted">{fmtTime(c.updated_at || c.created_at)}</span>
                </button>
                {isOpen && (
                  <div className="grid gap-4 border-t border-rule bg-[var(--panel)] px-4 py-3 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
                    <div>
                      <div className="mb-1.5 text-[11.5px] font-medium text-muted">So sánh phương án (Counterfactual)</div>
                      {c.analysis?.options?.length ? (
                        <div className="card">
                          <CfTable data={c.analysis} chosen={c.chosen} />
                        </div>
                      ) : (
                        <div className="text-[12.5px] text-muted">Chưa đến bước so sánh phương án.</div>
                      )}
                      {c.actions?.length > 0 && (
                        <div className="mt-3 flex flex-wrap gap-2 text-[12.5px]">
                          {c.actions.map((a) => (
                            <span key={a.action_id} className="inline-flex items-center gap-1.5">
                              <span className="num">{a.action_id}</span>
                              <Badge tone={ACTION_STATUS[a.status]?.tone ?? "slate"}>{ACTION_STATUS[a.status]?.label ?? a.status}</Badge>
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                    <div>
                      <div className="mb-1.5 text-[11.5px] font-medium text-muted">Dòng thời gian</div>
                      <ol className="space-y-1.5 border-l border-rule pl-3">
                        {c.timeline.map((e, i) => (
                          <li key={i} className="relative text-[12.5px]">
                            <span className="absolute -left-[15.5px] top-[6px] size-1.5 rounded-full bg-[var(--rule-strong)]" />
                            <span className="font-medium">{EVENT_VI[e.event] ?? e.event}</span>
                            <span className="num text-[11px] text-muted"> · {fmtTime(e.at)}</span>
                            {e.detail != null && <div className="text-[12px] text-muted">{typeof e.detail === "string" ? e.detail : JSON.stringify(e.detail)}</div>}
                          </li>
                        ))}
                      </ol>
                    </div>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
