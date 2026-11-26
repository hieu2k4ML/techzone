"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { useToast } from "@/components/ui";
import { api, ApiError, fmtTime } from "@/lib/api";
import type { Alert } from "@/lib/ops";
import { ACTION_STATUS, ALERT_RULE, SEVERITY } from "@/lib/ops";
import { Empty, Segmented, Toolbar } from "./common";

// Proactive Customer Support: vấn đề hệ thống tự phát hiện trước khi khách phải hỏi. Thông báo tới khách KHÔNG tự gửi:
// mỗi cảnh báo hướng tới khách kèm một đề xuất thông báo nằm trong tab Phê duyệt.

type Filter = "open" | "all";

export function ProactivePanel({ onChanged }: { onChanged?: () => void }) {
  const toast = useToast();
  const [filter, setFilter] = useState<Filter>("open");
  const [rows, setRows] = useState<Alert[] | null>(null);
  const [scanning, setScanning] = useState(false);

  const load = useCallback(() => {
    api
      .alerts(filter === "open" ? "open,notified" : undefined)
      .then(setRows)
      .catch((e: ApiError) => toast(e.message, "error"));
  }, [filter, toast]);

  useEffect(() => {
    setRows(null);
    load();
  }, [load]);

  const scan = async () => {
    setScanning(true);
    try {
      const run = await api.scanAlerts();
      toast(run.summary || "Đã quét");
      load();
      onChanged?.();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Quét thất bại", "error");
    } finally {
      setScanning(false);
    }
  };

  const setStatus = async (a: Alert, status: "resolved" | "dismissed") => {
    try {
      await api.setAlertStatus(a.alert_id, status);
      toast(status === "resolved" ? "Đã đánh dấu xử lý xong" : "Đã bỏ qua cảnh báo");
      load();
      onChanged?.();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thao tác thất bại", "error");
    }
  };

  return (
    <div>
      <Toolbar title="Hỗ trợ chủ động" hint="Giao trễ, đơn treo, lỗi đã biết của hãng, SLA hoàn tiền / phê duyệt / chờ nhân viên, khách khiếu nại nhiều lần">
        <Segmented value={filter} onChange={setFilter} options={[{ key: "open", label: "Đang mở" }, { key: "all", label: "Tất cả" }]} />
        <button onClick={scan} disabled={scanning} className="btn-primary h-7 px-2.5 text-[12px]">
          {scanning ? "Đang quét…" : "Quét ngay"}
        </button>
      </Toolbar>
      {!rows ? (
        <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-12" />)}</div>
      ) : rows.length === 0 ? (
        <Empty>{filter === "open" ? "Không có vấn đề nào đang mở." : "Chưa phát hiện vấn đề nào."}</Empty>
      ) : (
        <ul>
          {rows.map((a) => {
            const sev = SEVERITY[a.severity] ?? SEVERITY.low;
            const act = a.action_status ? ACTION_STATUS[a.action_status as keyof typeof ACTION_STATUS] : null;
            const live = a.status === "open" || a.status === "notified";
            return (
              <li key={a.alert_id} className="row-hover flex flex-wrap items-start gap-x-4 gap-y-2 border-b border-rule px-4 py-3 last:border-0">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone={sev.tone} dot={a.severity === "high" && live}>
                      {sev.label}
                    </Badge>
                    <span className="text-[12px] font-medium text-muted">{ALERT_RULE[a.rule] ?? a.rule}</span>
                    <span className="text-[13px] font-semibold">{a.title}</span>
                    {!live && <Badge tone="slate">{a.status === "resolved" ? "Đã xử lý" : "Đã bỏ qua"}</Badge>}
                  </div>
                  {a.suggested_message && (
                    <div className="mt-1.5 rounded-[6px] border border-rule bg-[var(--panel)] px-3 py-2 text-[12.5px]">
                      <span className="text-[11.5px] font-medium text-muted">Đề xuất nhắn khách: </span>
                      {a.suggested_message}
                    </div>
                  )}
                  <div className="mt-1 flex flex-wrap gap-x-3 text-[12px] text-muted">
                    {a.customer_id && <span className="num">{a.customer_id}</span>}
                    {a.order_id && <span className="num">{a.order_id}</span>}
                    {a.note && <span>{a.note}</span>}
                    {a.action_id && (
                      <span>
                        Thông báo <span className="num">{a.action_id}</span>: {act?.label ?? a.action_status}
                      </span>
                    )}
                    {a.mentioned_in_chat && <span>Đã nhắc trong chat</span>}
                    <span className="num">{fmtTime(a.created_at)}</span>
                  </div>
                </div>
                {live && (
                  <div className="flex shrink-0 gap-1.5">
                    <button onClick={() => setStatus(a, "resolved")} className="btn-ghost h-7 px-2.5 text-[12px]">
                      Đã xử lý
                    </button>
                    <button onClick={() => setStatus(a, "dismissed")} className="btn-ghost h-7 px-2.5 text-[12px]">
                      Bỏ qua
                    </button>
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
