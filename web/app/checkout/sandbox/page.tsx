"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { CheckCircle2, FlaskConical, Loader2, XCircle } from "lucide-react";
import { api, ApiError, customerSession, vnd } from "@/lib/api";
import type { SandboxTxn } from "@/lib/types";

// Cổng thanh toán thử nghiệm của cửa hàng (PAYMENT_SANDBOX=true): thay cho VNPay / MoMo khi chưa có tài khoản merchant.
// Không trừ tiền; kết quả đi qua cùng luồng ghi nhận với cổng thật (app/payments/service.py).
function Sandbox() {
  const router = useRouter();
  const txnRef = useSearchParams().get("txn") ?? "";
  const [txn, setTxn] = useState<SandboxTxn | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"ok" | "cancel" | null>(null);

  useEffect(() => {
    if (!customerSession.token()) {
      router.replace(`/account/login?next=${encodeURIComponent(`/checkout/sandbox?txn=${txnRef}`)}`);
      return;
    }
    api.sandboxTxn(txnRef).then(setTxn).catch((e) => setError(e instanceof ApiError ? e.message : "Không tải được giao dịch"));
  }, [txnRef, router]);

  const finish = async (success: boolean) => {
    if (!txn) return;
    setBusy(success ? "ok" : "cancel");
    try {
      await api.sandboxComplete(txn.txn_ref, success);
      router.replace(`/checkout/result?order=${txn.order_id}&txn=${txn.txn_ref}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Không gửi được kết quả");
      setBusy(null);
    }
  };

  return (
    <div className="-mx-4 -my-6 min-h-[calc(100dvh-3rem)] bg-[#F8FAFC] px-4 py-10 sm:-mx-6 sm:px-6 dark:bg-[var(--paper)]">
      <div className="mx-auto max-w-md overflow-hidden rounded-xl border border-slate-200/80 bg-white shadow-[0_1px_3px_rgba(0,0,0,0.04)] dark:border-white/10 dark:bg-[#111316]">
        <div className="flex items-center gap-2 border-b border-amber-200/70 bg-amber-50 px-5 py-3 text-[12.5px] font-medium text-amber-800 dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-200">
          <FlaskConical className="size-4" /> Cổng thanh toán thử nghiệm · không trừ tiền thật
        </div>
        <div className="p-6">
          {error ? (
            <div className="rounded-lg bg-rose-50 px-3 py-2 text-[13px] text-rose-700 dark:bg-rose-500/10 dark:text-rose-300">{error}</div>
          ) : !txn ? (
            <div className="h-40 animate-pulse rounded-lg bg-slate-100 dark:bg-white/5" />
          ) : (
            <>
              <div className="text-[12.5px] text-slate-500">Giả lập thanh toán qua {txn.provider_label}</div>
              <div className="mt-1 text-[28px] font-semibold tracking-[-0.02em] tabular-nums text-slate-900 dark:text-slate-100">{vnd(txn.amount)}</div>
              <dl className="mt-4 space-y-1.5 text-[13px]">
                <div className="flex justify-between gap-3">
                  <dt className="text-slate-500">Đơn hàng</dt>
                  <dd className="font-mono text-slate-800 dark:text-slate-100">{txn.order_id}</dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt className="text-slate-500">Mã giao dịch</dt>
                  <dd className="font-mono text-slate-800 dark:text-slate-100">{txn.txn_ref}</dd>
                </div>
              </dl>
              {txn.status !== "pending" ? (
                <p className="mt-5 rounded-lg bg-slate-50 px-3 py-2 text-[13px] text-slate-600 dark:bg-white/5 dark:text-slate-300">
                  Giao dịch này đã kết thúc ({txn.status === "paid" ? "đã thanh toán" : "không thành công"}).
                </p>
              ) : (
                <div className="mt-6 grid gap-2">
                  <button
                    onClick={() => finish(true)}
                    disabled={!!busy}
                    className="inline-flex h-11 items-center justify-center gap-2 rounded-lg bg-blue-600 text-[14px] font-medium text-white transition hover:bg-blue-700 disabled:opacity-60"
                  >
                    {busy === "ok" ? <Loader2 className="size-4 animate-spin" /> : <CheckCircle2 className="size-4" />} Thanh toán thành công
                  </button>
                  <button
                    onClick={() => finish(false)}
                    disabled={!!busy}
                    className="inline-flex h-11 items-center justify-center gap-2 rounded-lg border border-slate-200 text-[14px] font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-60 dark:border-white/10 dark:text-slate-200"
                  >
                    {busy === "cancel" ? <Loader2 className="size-4 animate-spin" /> : <XCircle className="size-4" />} Huỷ giao dịch
                  </button>
                </div>
              )}
              <p className="mt-4 text-[11.5px] leading-relaxed text-slate-400">
                Trang này chỉ có khi máy chủ bật PAYMENT_SANDBOX. Khi chạy thật, khách được chuyển sang trang của VNPay / MoMo.
              </p>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

export default function SandboxGatewayPage() {
  return (
    <Suspense>
      <Sandbox />
    </Suspense>
  );
}
