"use client";

import { useCallback, useEffect, useState } from "react";
import { Download, RefreshCw, Search } from "lucide-react";
import { Badge } from "@/components/Badge";
import { Empty, Segmented, Toolbar } from "@/components/ops/common";
import { api, fmtTime, vnd, type PaymentTxn, type Reconciliation, type ReconIssue } from "@/lib/api";

// Thanh toán online + đối soát: giao dịch VNPay / MoMo theo ngày, hỏi cổng trạng thái một giao dịch, báo cáo đối soát.
// Báo cáo tự động chạy mỗi sáng cho ngày hôm trước (app/payments/reconcile.py); quản trị viên chạy lại được cho ngày bất kỳ.

const TXN_STATUS = {
  pending: { label: "Đang chờ", tone: "amber" },
  paid: { label: "Đã trả", tone: "green" },
  failed: { label: "Thất bại", tone: "slate" },
} as const;
const SEVERITY = { high: { label: "Nghiêm trọng", tone: "red" }, medium: { label: "Cần xem", tone: "amber" }, low: { label: "Lưu ý", tone: "slate" } } as const;
const ISSUE_LABEL: Record<string, string> = {
  gateway_not_paid: "Cổng không xác nhận đã trả",
  gateway_amount_mismatch: "Lệch số tiền với cổng",
  cancelled_without_refund: "Đơn huỷ chưa hoàn tiền",
  order_missing: "Không có đơn hàng",
  duplicate_payment: "Thanh toán trùng",
  stuck: "Giao dịch treo",
  order_not_updated: "Đơn chưa cập nhật",
  late_success: "Ghi nhận muộn",
  paid_without_gateway: "Đã trả nhưng không qua cổng",
  query_error: "Không hỏi được cổng",
};
const PROVIDER: Record<string, string> = { vnpay: "VNPay", momo: "MoMo" };

const todayVN = () => new Date(Date.now() + 7 * 3600_000).toISOString().slice(0, 10);

export function PaymentsPanel({ isAdmin }: { isAdmin: boolean }) {
  const [view, setView] = useState<"txns" | "reports">("txns");
  return (
    <div>
      <Toolbar title="Thanh toán & đối soát" hint="Giao dịch VNPay / MoMo, hỏi trạng thái tại cổng khi IPN không tới, báo cáo đối soát theo ngày">
        <Segmented value={view} onChange={setView} options={[{ key: "txns", label: "Giao dịch" }, { key: "reports", label: "Báo cáo đối soát" }]} />
      </Toolbar>
      {view === "txns" ? <Transactions /> : <Reports isAdmin={isAdmin} />}
    </div>
  );
}

function Transactions() {
  const [day, setDay] = useState(todayVN());
  const [status, setStatus] = useState<"all" | PaymentTxn["status"]>("all");
  const [rows, setRows] = useState<PaymentTxn[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const load = useCallback(() => {
    setRows(null);
    api.payments(day, status === "all" ? undefined : status).then((r) => setRows(r.items)).catch(() => setRows([]));
  }, [day, status]);
  useEffect(load, [load]);

  const check = async (t: PaymentTxn) => {
    setBusy(t.txn_ref);
    setNote(null);
    try {
      const r = await api.checkPayment(t.txn_ref);
      setNote(`${t.txn_ref}: ${r.detail}${r.outcome === "paid" ? " — đã ghi nhận thanh toán" : ""}`);
      setRows((rs) => rs?.map((x) => (x.txn_ref === t.txn_ref ? r.payment : x)) ?? rs);
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Không hỏi được cổng");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div>
      <div className="flex flex-wrap items-center gap-2 border-b border-rule px-4 py-2.5">
        <input type="date" value={day} max={todayVN()} onChange={(e) => setDay(e.target.value)} className="field h-8 text-[12.5px]" aria-label="Ngày" />
        <Segmented value={status} onChange={setStatus} options={[{ key: "all", label: "Tất cả" }, { key: "pending", label: "Đang chờ" }, { key: "paid", label: "Đã trả" }, { key: "failed", label: "Thất bại" }]} />
        <button onClick={load} className="btn-ghost h-8 px-2" aria-label="Tải lại"><RefreshCw className="size-3.5" /></button>
        {note && <span className="text-[12px] text-muted">{note}</span>}
      </div>
      {!rows ? (
        <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-8" />)}</div>
      ) : !rows.length ? (
        <Empty>Không có giao dịch nào trong ngày này.</Empty>
      ) : (
        <table className="w-full text-[12.5px]">
          <thead>
            <tr className="border-b border-rule text-left text-[11.5px] text-muted">
              <th className="px-4 py-2 font-medium">Giao dịch</th>
              <th className="py-2 font-medium">Cổng</th>
              <th className="py-2 text-right font-medium">Số tiền</th>
              <th className="py-2 pl-4 font-medium">Trạng thái</th>
              <th className="py-2 font-medium">Đối soát</th>
              <th className="px-4 py-2" />
            </tr>
          </thead>
          <tbody>
            {rows.map((t) => (
              <tr key={t.txn_ref} className="border-b border-rule align-top last:border-0">
                <td className="px-4 py-1.5">
                  <div className="num">{t.txn_ref}</div>
                  <div className="text-[11px] text-muted">{fmtTime(t.created_at)} · đơn <span className="num">{t.order_id}</span></div>
                </td>
                <td className="py-1.5 pr-2">{PROVIDER[t.provider] ?? t.provider}{t.sandbox && <span className="ml-1 text-[11px] text-muted">(thử nghiệm)</span>}</td>
                <td className="num py-1.5 text-right">{vnd(t.amount)}</td>
                <td className="py-1.5 pl-4 pr-2">
                  <Badge tone={TXN_STATUS[t.status].tone}>{t.result_code === "expired" ? "Hết hạn" : TXN_STATUS[t.status].label}</Badge>
                  {t.message && <div className="mt-0.5 max-w-[260px] text-[11px] text-muted">{t.message}</div>}
                </td>
                <td className="py-1.5 pr-2 text-[11.5px] text-muted">
                  {t.check_count ? <>Hỏi cổng {t.check_count} lần<br />{t.checked_at && fmtTime(t.checked_at)}</> : "–"}
                </td>
                <td className="px-4 py-1.5 text-right">
                  {!t.sandbox && (
                    <button disabled={busy === t.txn_ref} onClick={() => check(t)} className="btn-ghost h-7 gap-1 px-2 text-[12px]">
                      <Search className="size-3.5" />{busy === t.txn_ref ? "Đang hỏi…" : "Hỏi cổng"}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function Reports({ isAdmin }: { isAdmin: boolean }) {
  const [list, setList] = useState<Reconciliation[] | null>(null);
  const [sel, setSel] = useState<Reconciliation | null>(null);
  const [day, setDay] = useState(todayVN());
  const [verify, setVerify] = useState(true);
  const [running, setRunning] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    api.reconciliations().then((l) => {
      setList(l);
      setSel((s) => s ?? l[0] ?? null);
    }).catch(() => setList([]));
  }, []);
  useEffect(load, [load]);

  const run = async () => {
    setRunning(true);
    setErr(null);
    try {
      const r = await api.runReconciliation(day, verify);
      setSel(r);
      load();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Không chạy được đối soát");
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="grid min-h-[420px] grid-cols-[260px_1fr]">
      <aside className="border-r border-rule">
        {isAdmin && (
          <div className="space-y-2 border-b border-rule p-3">
            <input type="date" value={day} max={todayVN()} onChange={(e) => setDay(e.target.value)} className="field h-8 w-full text-[12.5px]" aria-label="Ngày đối soát" />
            <label className="flex items-center gap-2 text-[12px] text-muted">
              <input type="checkbox" checked={verify} onChange={(e) => setVerify(e.target.checked)} />
              Hỏi lại cổng cả giao dịch đã ghi nhận
            </label>
            <button onClick={run} disabled={running} className="btn-primary h-8 w-full text-[12.5px]">{running ? "Đang đối soát…" : "Chạy đối soát"}</button>
            {err && <div className="text-[12px] text-red-600">{err}</div>}
          </div>
        )}
        {!list ? (
          <div className="space-y-2 p-3">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-10" />)}</div>
        ) : !list.length ? (
          <div className="p-4 text-[12.5px] text-muted">Chưa có báo cáo. Báo cáo tự động chạy mỗi sáng cho ngày hôm trước.</div>
        ) : (
          <ul>
            {list.map((r) => (
              <li key={r.recon_id}>
                <button onClick={() => api.reconciliation(r.recon_id).then(setSel)}
                  className={`w-full border-b border-rule px-3 py-2 text-left text-[12.5px] hover:bg-slate-50 ${sel?.recon_id === r.recon_id ? "bg-blue-50/60" : ""}`}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="num font-medium">{r.day}</span>
                    {r.status === "ok" ? <Badge tone="green">Khớp</Badge> : <Badge tone="red">{r.open_issues} vấn đề</Badge>}
                  </div>
                  <div className="text-[11px] text-muted">{r.actor === "system" ? "Tự động" : r.actor} · {fmtTime(r.created_at)}</div>
                </button>
              </li>
            ))}
          </ul>
        )}
      </aside>
      <section className="min-w-0">{sel ? <ReportDetail r={sel} /> : <Empty>Chọn một báo cáo.</Empty>}</section>
    </div>
  );
}

function ReportDetail({ r }: { r: Reconciliation }) {
  const open = r.issues.filter((i) => !i.fixed);
  const fixed = r.issues.filter((i) => i.fixed);
  return (
    <div className="p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="text-[15px] font-semibold">Đối soát ngày {r.day}</div>
          <div className="text-[12px] text-muted">
            {r.recon_id} · {r.actor === "system" ? "tự động" : r.actor} · {r.verify ? "đã hỏi lại cổng" : "không hỏi lại cổng"}
          </div>
        </div>
        <button onClick={() => api.downloadReconciliationCsv(r.recon_id)} className="btn-ghost h-8 gap-1.5 px-2.5 text-[12.5px]">
          <Download className="size-3.5" />Tải CSV
        </button>
      </div>

      <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Kpi label="Giao dịch" value={String(r.transactions)} />
        <Kpi label="Tiền đã thu (thật)" value={vnd(r.paid_amount)} />
        <Kpi label="Cần xử lý" value={String(open.length)} tone={open.length ? "red" : undefined} />
        <Kpi label="Đã tự sửa" value={String(fixed.length)} />
      </div>

      {r.totals.length > 0 && (
        <table className="mt-4 w-full text-[12.5px]">
          <thead>
            <tr className="border-b border-rule text-left text-[11.5px] text-muted">
              <th className="py-2 font-medium">Cổng</th>
              <th className="py-2 text-right font-medium">Giao dịch</th>
              <th className="py-2 text-right font-medium">Đã trả</th>
              <th className="py-2 text-right font-medium">Số tiền</th>
              <th className="py-2 text-right font-medium">Thất bại</th>
              <th className="py-2 text-right font-medium">Hết hạn</th>
              <th className="py-2 text-right font-medium">Đang chờ</th>
            </tr>
          </thead>
          <tbody>
            {r.totals.map((b) => (
              <tr key={b.provider + b.sandbox} className="border-b border-rule last:border-0">
                <td className="py-1.5">{PROVIDER[b.provider] ?? b.provider}{b.sandbox && <span className="ml-1 text-[11px] text-muted">(thử nghiệm)</span>}</td>
                <td className="num py-1.5 text-right">{b.transactions}</td>
                <td className="num py-1.5 text-right">{b.paid}</td>
                <td className="num py-1.5 text-right">{vnd(b.paid_amount)}</td>
                <td className="num py-1.5 text-right">{b.failed}</td>
                <td className="num py-1.5 text-right">{b.expired}</td>
                <td className="num py-1.5 text-right">{b.pending}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h3 className="mt-5 text-[13px] font-semibold">Vấn đề</h3>
      {!r.issues.length ? (
        <div className="mt-2 rounded-lg border border-rule px-3 py-4 text-center text-[12.5px] text-muted">Mọi giao dịch khớp với đơn hàng và cổng thanh toán.</div>
      ) : (
        <ul className="mt-2 divide-y divide-rule rounded-lg border border-rule">
          {[...open, ...fixed].map((i, n) => <IssueRow key={n} i={i} />)}
        </ul>
      )}
    </div>
  );
}

function IssueRow({ i }: { i: ReconIssue }) {
  return (
    <li className={`flex flex-wrap items-start gap-3 px-3 py-2 text-[12.5px] ${i.fixed ? "opacity-70" : ""}`}>
      <div className="w-28 shrink-0">{i.fixed ? <Badge tone="green">Đã tự sửa</Badge> : <Badge tone={SEVERITY[i.severity].tone}>{SEVERITY[i.severity].label}</Badge>}</div>
      <div className="min-w-0 flex-1">
        <div className="font-medium">{ISSUE_LABEL[i.kind] ?? i.kind}</div>
        <div className="text-muted">{i.detail}</div>
      </div>
      <div className="text-right text-[11.5px] text-muted">
        {i.txn_ref && <div className="num">{i.txn_ref}</div>}
        {i.order_id && <div>đơn <span className="num">{i.order_id}</span></div>}
        {i.amount != null && <div className="num">{vnd(i.amount)}</div>}
      </div>
    </li>
  );
}

function Kpi({ label, value, tone }: { label: string; value: string; tone?: "red" }) {
  return (
    <div className="rounded-lg border border-rule px-3 py-2">
      <div className="text-[11.5px] text-muted">{label}</div>
      <div className={`num mt-0.5 text-[16px] font-semibold ${tone === "red" ? "text-red-600" : ""}`}>{value}</div>
    </div>
  );
}
