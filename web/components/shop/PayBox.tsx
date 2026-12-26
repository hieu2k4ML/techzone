"use client";

import { useEffect, useState } from "react";
import { AlertCircle, Clock, CreditCard, Loader2, Wallet } from "lucide-react";
import { api, ApiError, vnd } from "@/lib/api";
import type { OnlineMethod, OnlineProvider, Order } from "@/lib/types";

export const ONLINE_ICON: Record<OnlineProvider, typeof CreditCard> = { vnpay: CreditCard, momo: Wallet };

const STATUS_TEXT: Record<string, string> = {
  not_started: "Đơn đang chờ thanh toán.",
  pending: "Giao dịch đang chờ anh/chị hoàn tất ở cổng thanh toán.",
  expired: "Link thanh toán đã hết hạn.",
  failed: "Thanh toán chưa thành công.",
};

// Đơn chờ thanh toán VNPay / MoMo: trạng thái giao dịch gần nhất + nút thanh toán (lại). Dùng ở trang kết quả, đặt hàng, Tài khoản.
export function PayBox({ order, compact = false }: { order: Order; compact?: boolean }) {
  const [methods, setMethods] = useState<Record<OnlineProvider, OnlineMethod> | null>(null);
  const [busy, setBusy] = useState<OnlineProvider | null>(null);
  const [error, setError] = useState<string | null>(order.payment_error ?? null);

  useEffect(() => {
    api.shopOptions().then((o) => setMethods(o.online)).catch(() => {});
  }, []);

  if (order.payment_status !== "awaiting_payment" || order.status === "cancelled") return null;
  const p = order.payment;
  const usable = (Object.keys(methods ?? {}) as OnlineProvider[]).filter((k) => {
    const m = methods![k];
    return m.available && order.total >= m.min_amount && order.total <= m.max_amount;
  });
  // cổng khách đã chọn lên đầu
  usable.sort((a, b) => Number(b === order.payment_method) - Number(a === order.payment_method));

  const pay = async (provider: OnlineProvider) => {
    setBusy(provider);
    setError(null);
    try {
      const start = await api.payOrder(order.order_id, provider);
      window.location.assign(start.payment_url);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Chưa tạo được thanh toán, anh/chị thử lại giúp em.");
      setBusy(null);
    }
  };

  const failedMsg = p?.status === "failed" && p.message ? ` ${p.message}.` : "";
  return (
    <div className={`${compact ? "" : "mt-6"} rounded-xl border border-blue-200/80 bg-blue-50/50 p-4 dark:border-blue-500/20 dark:bg-blue-500/10`}>
      <div className="flex items-center gap-2 text-[13.5px] font-semibold text-slate-900 dark:text-slate-100">
        {p?.status === "failed" ? <AlertCircle className="size-4 text-rose-600" /> : <Clock className="size-4 text-blue-600" />}
        Thanh toán {vnd(order.total)} để cửa hàng giao hàng
      </div>
      <p className="mt-1 text-[12.5px] text-slate-600 dark:text-slate-300">
        {STATUS_TEXT[p?.status ?? "not_started"] ?? STATUS_TEXT.not_started}
        {failedMsg} Hàng của anh/chị vẫn đang được giữ.
      </p>
      {error && <div className="mt-2.5 rounded-lg bg-rose-50 px-3 py-2 text-[12.5px] text-rose-700 dark:bg-rose-500/10 dark:text-rose-300">{error}</div>}
      <div className="mt-3 flex flex-wrap gap-2">
        {methods === null ? (
          <div className="h-9 w-40 animate-pulse rounded-lg bg-white/70 dark:bg-white/5" />
        ) : usable.length ? (
          usable.map((k) => {
            const Icon = ONLINE_ICON[k];
            const primary = k === usable[0];
            return (
              <button
                key={k}
                onClick={() => pay(k)}
                disabled={!!busy}
                className={`inline-flex h-9 items-center gap-1.5 rounded-lg px-3.5 text-[13px] font-medium transition disabled:opacity-60 ${
                  primary
                    ? "bg-blue-600 text-white hover:bg-blue-700"
                    : "border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 dark:border-white/10 dark:bg-transparent dark:text-slate-200"
                }`}
              >
                {busy === k ? <Loader2 className="size-3.5 animate-spin" /> : <Icon className="size-3.5" />}
                {p && p.status !== "not_started" && k === p.provider ? "Thanh toán lại" : "Thanh toán"} qua {methods[k].label}
                {methods[k].sandbox && <span className={`text-[11px] ${primary ? "text-blue-100" : "text-slate-400"}`}>(thử nghiệm)</span>}
              </button>
            );
          })
        ) : (
          <span className="text-[12.5px] text-slate-500">Cổng thanh toán online đang tạm tắt, anh/chị liên hệ hotline để được hỗ trợ.</span>
        )}
      </div>
    </div>
  );
}
