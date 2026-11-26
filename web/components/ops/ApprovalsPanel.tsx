"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Modal, useToast } from "@/components/ui";
import { api, ApiError, fmtTime, vnd } from "@/lib/api";
import type { ActionRequest, PermissionMatrix } from "@/lib/ops";
import { ACTION_STATUS, ACTOR, RISK, ROLE_VI } from "@/lib/ops";
import { Checks, Empty, Segmented, Timeline, Toolbar } from "./common";

// Hàng chờ phê duyệt của Action Gateway: mọi thao tác có tác động thật (hoàn tiền, huỷ / đổi đơn, thông báo) do AI agent,
// hệ thống hoặc nhân viên yêu cầu. Duyệt = kiểm tra lại điều kiện rồi thực thi; không tự duyệt yêu cầu của chính mình.

type Filter = "pending" | "all";

export function ApprovalsPanel({ onChanged }: { onChanged?: () => void }) {
  const toast = useToast();
  const [filter, setFilter] = useState<Filter>("pending");
  const [rows, setRows] = useState<ActionRequest[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [deciding, setDeciding] = useState<{ rec: ActionRequest; approve: boolean } | null>(null);
  const [matrix, setMatrix] = useState<PermissionMatrix | null>(null);
  const [showMatrix, setShowMatrix] = useState(false);

  const load = useCallback(() => {
    api
      .actions(filter === "pending" ? "pending_approval" : undefined)
      .then(setRows)
      .catch((e: ApiError) => toast(e.message, "error"));
  }, [filter, toast]);

  useEffect(() => {
    setRows(null);
    load();
    const id = setInterval(load, 10_000);
    return () => clearInterval(id);
  }, [load]);

  const toggleMatrix = async () => {
    if (!matrix) setMatrix((await api.capabilities()).permissions);
    setShowMatrix((s) => !s);
  };

  const decide = async (note: string) => {
    if (!deciding) return;
    const { rec, approve } = deciding;
    try {
      const out = approve ? await api.approveAction(rec.action_id, note) : await api.rejectAction(rec.action_id, note);
      const st = ACTION_STATUS[out.status];
      toast(`${rec.action_id}: ${st?.label ?? out.status}${out.status === "blocked" ? ` (${out.note})` : ""}`, out.status === "executed" || out.status === "rejected" ? "success" : "error");
      setDeciding(null);
      load();
      onChanged?.();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thao tác thất bại", "error");
    }
  };

  return (
    <div>
      <Toolbar title="Phê duyệt thao tác" hint="Action Gateway: quyền hạn, điều kiện kiểm tra bằng code, phê duyệt theo số tiền và rủi ro, nhật ký đầy đủ">
        <Segmented value={filter} onChange={setFilter} options={[{ key: "pending", label: "Chờ duyệt" }, { key: "all", label: "Tất cả" }]} />
        <button onClick={toggleMatrix} className="btn-ghost h-7 px-2.5 text-[12px]">
          {showMatrix ? "Ẩn phân quyền" : "Bảng phân quyền"}
        </button>
      </Toolbar>

      {showMatrix && matrix && <MatrixView m={matrix} />}

      {!rows ? (
        <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-12" />)}</div>
      ) : rows.length === 0 ? (
        <Empty>{filter === "pending" ? "Không có thao tác nào chờ duyệt." : "Chưa có thao tác nào."}</Empty>
      ) : (
        <ul>
          {rows.map((r) => {
            const st = ACTION_STATUS[r.status] ?? { label: r.status, tone: "slate" as const };
            const passed = r.checks?.filter((c) => c.ok).length ?? 0;
            const isOpen = open === r.action_id;
            return (
              <li key={r.action_id} className="border-b border-rule last:border-0">
                <div className="row-hover flex flex-wrap items-start gap-x-4 gap-y-2 px-4 py-3">
                  <button onClick={() => setOpen(isOpen ? null : r.action_id)} className="min-w-0 flex-1 text-left">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="num text-[12px] font-medium">{r.action_id}</span>
                      <span className="text-[13px] font-semibold">{r.title}</span>
                      <Badge tone={st.tone} dot={r.status === "pending_approval"}>
                        {st.label}
                      </Badge>
                      {r.risk && r.risk !== "low" && <Badge tone={RISK[r.risk].tone}>{RISK[r.risk].label}</Badge>}
                    </div>
                    <div className="mt-0.5 text-[12.5px]">{r.summary}</div>
                    <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[12px] text-muted">
                      <span>
                        {ACTOR[r.requested_by.kind]}: <span className="num">{r.requested_by.id}</span>
                        {r.requested_by.verification && ` (xác thực ${r.requested_by.verification})`}
                      </span>
                      <span>
                        Điều kiện <span className="num">{passed}/{r.checks?.length ?? 0}</span>
                      </span>
                      {r.approval?.mode === "required" && (
                        <span>
                          Cần {ROLE_VI[r.approval.role ?? "agent"]} duyệt: {r.approval.reason}
                        </span>
                      )}
                      <span className="num">{fmtTime(r.created_at)}</span>
                    </div>
                    {r.note && r.status !== "pending_approval" && <div className="mt-1 text-[12px] text-red-600 dark:text-red-400">{r.note}</div>}
                  </button>
                  {r.status === "pending_approval" && (
                    <div className="flex shrink-0 gap-1.5">
                      <button onClick={() => setDeciding({ rec: r, approve: true })} className="btn-primary h-7 px-2.5 text-[12px]">
                        Duyệt
                      </button>
                      <button onClick={() => setDeciding({ rec: r, approve: false })} className="btn-ghost h-7 px-2.5 text-[12px]">
                        Từ chối
                      </button>
                    </div>
                  )}
                </div>
                {isOpen && <Detail r={r} />}
              </li>
            );
          })}
        </ul>
      )}
      <DecideModal deciding={deciding} onClose={() => setDeciding(null)} onSubmit={decide} />
    </div>
  );
}

function Detail({ r }: { r: ActionRequest }) {
  const facts = Object.entries(r.facts || {}).filter(([k, v]) => v != null && v !== "" && !["reasons", "next_steps"].includes(k));
  return (
    <div className="grid gap-4 border-t border-rule bg-[var(--panel)] px-4 py-3 md:grid-cols-3">
      <div>
        <div className="mb-1.5 text-[11.5px] font-medium text-muted">Điều kiện</div>
        <Checks checks={r.checks || []} />
      </div>
      <div>
        <div className="mb-1.5 text-[11.5px] font-medium text-muted">Dữ kiện</div>
        <dl className="space-y-0.5 text-[12.5px]">
          {facts.map(([k, v]) => (
            <div key={k} className="flex gap-2">
              <dt className="num w-32 shrink-0 text-[11.5px] text-muted">{k}</dt>
              <dd className="min-w-0 break-words">{typeof v === "number" && /amount|total|value/.test(k) ? vnd(v) : String(v)}</dd>
            </div>
          ))}
        </dl>
        {r.result && (
          <>
            <div className="mb-1 mt-3 text-[11.5px] font-medium text-muted">Kết quả</div>
            <pre className="num whitespace-pre-wrap break-words text-[11px]">{JSON.stringify(r.result, null, 1)}</pre>
          </>
        )}
      </div>
      <div>
        <div className="mb-1.5 text-[11.5px] font-medium text-muted">Nhật ký</div>
        <Timeline events={r.history || []} />
      </div>
    </div>
  );
}

function DecideModal({ deciding, onClose, onSubmit }: { deciding: { rec: ActionRequest; approve: boolean } | null; onClose: () => void; onSubmit: (note: string) => Promise<void> }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => setNote(""), [deciding]);
  if (!deciding) return null;
  const { rec, approve } = deciding;
  return (
    <Modal open onClose={onClose} title={`${approve ? "Duyệt" : "Từ chối"}: ${rec.title}`}>
      <p className="text-[13px]">{rec.summary}</p>
      {approve && <p className="mt-2 text-[12.5px] text-muted">Hệ thống sẽ kiểm tra lại toàn bộ điều kiện trước khi thực hiện; nếu tình trạng đã thay đổi, thao tác bị chặn.</p>}
      <label className="mb-1.5 mt-4 block text-[12.5px] font-medium">{approve ? "Ghi chú (tuỳ chọn)" : "Lý do từ chối (khách sẽ nhận được)"}</label>
      <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} maxLength={500} autoFocus className="field resize-none" />
      <div className="mt-4 flex justify-end gap-2">
        <button onClick={onClose} className="btn-ghost">
          Huỷ
        </button>
        <button
          disabled={busy || (!approve && !note.trim())}
          onClick={async () => {
            setBusy(true);
            await onSubmit(note.trim());
            setBusy(false);
          }}
          className="btn-primary"
        >
          {busy ? "Đang xử lý…" : approve ? "Duyệt và thực hiện" : "Từ chối"}
        </button>
      </div>
    </Modal>
  );
}

function MatrixView({ m }: { m: PermissionMatrix }) {
  return (
    <div className="border-b border-rule bg-[var(--panel)] px-4 py-3">
      <div className="flex flex-wrap gap-x-6 gap-y-1 text-[12.5px]">
        <span>
          Tự động hoàn tối đa <span className="num font-medium">{vnd(m.thresholds.auto_refund_max_vnd)}</span>
        </span>
        <span>
          Trên <span className="num font-medium">{vnd(m.thresholds.admin_approval_above_vnd)}</span> cần quản trị viên
        </span>
        <span>
          Tối đa <span className="num font-medium">{m.thresholds.notification_daily_limit}</span> thông báo / khách / 24 giờ
        </span>
      </div>
      <div className="scroll-thin mt-3 overflow-x-auto">
        <table className="w-full text-[12.5px]">
          <thead>
            <tr className="border-b border-rule text-left text-[11.5px] text-muted">
              {["Thao tác", "AI agent", "Nhân viên", "Hệ thống", "Phê duyệt"].map((h) => (
                <th key={h} className="px-2 py-1.5 font-medium">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {m.actions.map((a) => (
              <tr key={a.action} className="border-b border-rule align-top last:border-0">
                <td className="px-2 py-1.5">
                  <div className="font-medium">{a.title}</div>
                  <div className="num text-[11px] text-muted">{a.action}</div>
                </td>
                <td className="px-2 py-1.5">{a.bot}</td>
                <td className="px-2 py-1.5">{a.staff}</td>
                <td className="px-2 py-1.5">{a.system}</td>
                <td className="px-2 py-1.5">{a.approval}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ul className="mt-2 space-y-0.5 text-[12px] text-muted">
        {m.rules.map((r) => (
          <li key={r}>· {r}</li>
        ))}
      </ul>
    </div>
  );
}
