"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Clock, Loader2, MessageCircle, XCircle } from "lucide-react";
import { api, ApiError, customerSession, vnd } from "@/lib/api";
import { PAYMENT } from "@/lib/orders";
import type { Order } from "@/lib/types";
import { PayBox } from "@/components/shop/PayBox";

// Khách quay về từ VNPay / MoMo / cổng thử nghiệm. Backend đã kiểm tra chữ ký trước khi chuyển về đây;
// trang này chỉ đọc trạng thái đơn từ server (không tin tham số trên URL).
const POLL_MS = 2000;
const POLL_MAX = 10; // IPN có thể đến sau trình duyệt vài giây

function Result() {
  const params = useSearchParams();
  const orderId = params.get("order");
  const txn = params.get("txn");
  const err = params.get("error");
  const [order, setOrder] = useState<Order | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [polls, setPolls] = useState(0);

  useEffect(() => {
    if (!orderId) return;
    if (!customerSession.token()) {
      setError("login");
      return;
    }
    let alive = true;
    api
      .customerOrder(orderId)
      .then((o) => alive && setOrder(o))
      .catch((e) => alive && setError(e instanceof ApiError ? e.message : "Không tải được đơn hàng"));
    return () => {
      alive = false;
    };
  }, [orderId, polls]);

  const waiting = order?.payment_status === "awaiting_payment" && order.payment?.status === "pending" && order.payment.txn_ref === txn;
  useEffect(() => {
    if (!waiting || polls >= POLL_MAX) return;
    const t = setTimeout(() => setPolls((n) => n + 1), POLL_MS);
    return () => clearTimeout(t);
  }, [waiting, polls]);

  if (err || !orderId) {
    return (
      <Card tone="rose" icon={AlertTriangle} title="Không xác nhận được kết quả thanh toán">
        Kết quả gửi về không hợp lệ nên cửa hàng chưa ghi nhận. Nếu tài khoản của anh/chị đã bị trừ tiền, vui lòng xem lại đơn trong trang Tài
        khoản hoặc nhắn cho cửa hàng để được kiểm tra.
        <Actions />
      </Card>
    );
  }
  if (error === "login") {
    return (
      <Card tone="slate" icon={Clock} title="Đăng nhập để xem kết quả thanh toán">
        <Link href={`/account/login?next=${encodeURIComponent(`/checkout/result?order=${orderId}${txn ? `&txn=${txn}` : ""}`)}`} className="mt-4 inline-flex h-10 items-center rounded-lg bg-blue-600 px-4 text-[13.5px] font-medium text-white hover:bg-blue-700">
          Đăng nhập
        </Link>
      </Card>
    );
  }
  if (error) return <Card tone="rose" icon={AlertTriangle} title={error}><Actions /></Card>;
  if (!order) return <Card tone="slate" icon={Loader2} spin title="Đang kiểm tra kết quả thanh toán…" />;

  const head = (
    <p className="mt-1 text-[13.5px] text-slate-500">
      Mã đơn <b className="font-mono text-slate-800 dark:text-slate-100">{order.order_id}</b> · {vnd(order.total)}
      {order.payment_provider_txn && <> · Mã giao dịch <span className="font-mono">{order.payment_provider_txn}</span></>}
    </p>
  );

  if (order.payment_status === "paid") {
    return (
      <Card tone="emerald" icon={CheckCircle2} title="Thanh toán thành công">
        {head}
        <p className="mt-3 text-[13.5px] text-slate-600 dark:text-slate-300">
          Cửa hàng đã nhận {vnd(order.total)} qua {PAYMENT[order.payment_method] ?? order.payment_method}
          {order.status === "cancelled" ? ". Đơn đã huỷ nên tiền sẽ được hoàn về phương thức thanh toán gốc trong 3–7 ngày làm việc." : ". Đơn sẽ sớm được giao cho đơn vị vận chuyển."}
        </p>
        <Actions />
      </Card>
    );
  }
  if (order.status === "cancelled") {
    return (
      <Card tone="slate" icon={XCircle} title="Đơn hàng đã huỷ">
        {head}
        <Actions />
      </Card>
    );
  }
  if (waiting && polls < POLL_MAX) {
    return (
      <Card tone="slate" icon={Loader2} spin title="Đang chờ cổng thanh toán xác nhận…">
        {head}
      </Card>
    );
  }
  return (
    <Card tone="amber" icon={order.payment?.status === "failed" ? XCircle : Clock} title={order.payment?.status === "failed" ? "Thanh toán chưa thành công" : "Đơn đang chờ thanh toán"}>
      {head}
      <PayBox order={order} />
      <Actions />
    </Card>
  );
}

const TONES = {
  emerald: "bg-emerald-50 text-emerald-600 ring-emerald-100 dark:bg-emerald-500/10 dark:ring-emerald-500/20",
  rose: "bg-rose-50 text-rose-600 ring-rose-100 dark:bg-rose-500/10 dark:ring-rose-500/20",
  amber: "bg-amber-50 text-amber-600 ring-amber-100 dark:bg-amber-500/10 dark:ring-amber-500/20",
  slate: "bg-slate-50 text-slate-500 ring-slate-100 dark:bg-white/5 dark:ring-white/10",
};

function Card({
  tone,
  icon: Icon,
  spin,
  title,
  children,
}: {
  tone: keyof typeof TONES;
  icon: typeof Clock;
  spin?: boolean;
  title: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="-mx-4 -my-6 min-h-[calc(100dvh-3rem)] bg-[#F8FAFC] px-4 py-10 sm:-mx-6 sm:px-6 dark:bg-[var(--paper)]">
      <div className="mx-auto max-w-2xl rounded-xl border border-slate-200/80 bg-white p-6 shadow-[0_1px_3px_rgba(0,0,0,0.04)] sm:p-8 dark:border-white/10 dark:bg-[#111316]">
        <div className="flex items-start gap-4">
          <span className={`grid size-11 shrink-0 place-items-center rounded-full ring-1 ${TONES[tone]}`}>
            <Icon className={`size-6 ${spin ? "animate-spin" : ""}`} />
          </span>
          <div className="min-w-0 flex-1">
            <h1 className="text-[20px] font-semibold text-slate-900 dark:text-slate-100">{title}</h1>
            <div className="text-[13.5px] text-slate-600 dark:text-slate-300">{children}</div>
          </div>
        </div>
      </div>
    </div>
  );
}

function Actions() {
  return (
    <div className="mt-6 flex flex-wrap gap-2">
      <Link href="/account" className="inline-flex h-10 items-center rounded-lg bg-blue-600 px-4 text-[13.5px] font-medium text-white hover:bg-blue-700">
        Xem đơn hàng
      </Link>
      <Link href="/chat" className="inline-flex h-10 items-center gap-1.5 rounded-lg border border-slate-200 px-4 text-[13.5px] font-medium text-slate-700 hover:bg-slate-50 dark:border-white/10 dark:text-slate-200">
        <MessageCircle className="size-4" /> Nhắn cửa hàng
      </Link>
      <Link href="/shop" className="inline-flex h-10 items-center px-3 text-[13.5px] font-medium text-slate-500 hover:text-blue-600">
        Tiếp tục mua sắm
      </Link>
    </div>
  );
}

export default function PaymentResultPage() {
  return (
    <Suspense>
      <Result />
    </Suspense>
  );
}
