"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Empty, Segmented, Toolbar } from "@/components/ops/common";
import { api, fmtTime } from "@/lib/api";

// Nhật ký bảo mật (chỉ quản trị viên): đăng nhập, quản lý nhân viên, mọi thao tác thay đổi dữ liệu trên /admin, lần bị từ chối quyền.
export type AuditRow = {
  audit_id: string;
  created_at: string;
  actor: string;
  action: string;
  target: string | null;
  status: "ok" | "failed" | "denied";
  ip: string | null;
  detail: Record<string, unknown>;
};

const OUTCOME = { ok: { label: "Thành công", tone: "green" }, failed: { label: "Thất bại", tone: "amber" }, denied: { label: "Bị từ chối", tone: "red" } } as const;
type Filter = "all" | "failed" | "denied";

export function AuditPanel() {
  const [rows, setRows] = useState<AuditRow[] | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [actor, setActor] = useState("");
  useEffect(() => {
    setRows(null);
    const t = setTimeout(() => {
      api.auditLog({ outcome: filter === "all" ? undefined : filter, actor: actor.trim() || undefined }).then(setRows).catch(() => setRows([]));
    }, 250);
    return () => clearTimeout(t);
  }, [filter, actor]);
  return (
    <div>
      <Toolbar title="Nhật ký bảo mật" hint="Đăng nhập, đăng ký, đổi mật khẩu, quản lý nhân viên, mọi thao tác thay đổi dữ liệu trên dashboard, lần bị từ chối quyền">
        <input value={actor} onChange={(e) => setActor(e.target.value)} placeholder="Lọc theo người (vd. staff:minh)" className="field h-8 w-56 text-[12.5px]" aria-label="Lọc theo người" />
        <Segmented value={filter} onChange={setFilter} options={[{ key: "all", label: "Tất cả" }, { key: "failed", label: "Thất bại" }, { key: "denied", label: "Bị từ chối" }]} />
      </Toolbar>
      {!rows ? (
        <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-8" />)}</div>
      ) : !rows.length ? (
        <Empty>Chưa có mục nào.</Empty>
      ) : (
        <table className="w-full text-[12.5px]">
          <thead>
            <tr className="border-b border-rule text-left text-[11.5px] text-muted">
              <th className="px-4 py-2 font-medium">Thời điểm</th>
              <th className="py-2 font-medium">Người</th>
              <th className="py-2 font-medium">Thao tác</th>
              <th className="py-2 font-medium">Kết quả</th>
              <th className="px-4 py-2 font-medium">IP</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.audit_id} className="border-b border-rule align-top last:border-0" title={JSON.stringify(r.detail)}>
                <td className="num whitespace-nowrap px-4 py-1.5 text-muted">{fmtTime(r.created_at)}</td>
                <td className="num py-1.5 pr-2">{r.actor}</td>
                <td className="py-1.5 pr-2">
                  <span className="num">{r.action}</span>
                  {r.target && r.target !== r.action.split(" ")[1] && <div className="num text-[11px] text-muted">{r.target}</div>}
                </td>
                <td className="py-1.5 pr-2"><Badge tone={OUTCOME[r.status].tone}>{OUTCOME[r.status].label}</Badge></td>
                <td className="num px-4 py-1.5 text-muted">{r.ip ?? "–"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
