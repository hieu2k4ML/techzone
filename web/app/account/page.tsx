"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { AccountPortal } from "@/components/AccountPortal";
import { Badge } from "@/components/Badge";
import { ChatIcon } from "@/components/icons";
import { BankBox } from "@/components/shop/BankBox";
import { PayBox } from "@/components/shop/PayBox";
import { Avatar, useToast } from "@/components/ui";
import { api, ApiError, customerSession, fmtTime, vnd } from "@/lib/api";
import { ORDER_STATUS, PAYMENT } from "@/lib/orders";
import type { Customer, Order } from "@/lib/types";

export default function AccountPage() {
  const router = useRouter();
  const [me, setMe] = useState<Customer | null>(null);
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [portal, setPortal] = useState(false);
  const [cancelling, setCancelling] = useState<string | null>(null);
  const toast = useToast();

  useEffect(() => {
    // Chưa đăng nhập tài khoản khách: hiện cổng 3 vai trò (khách hàng / nhân viên / quản trị viên)
    if (!customerSession.token()) {
      setPortal(true);
      return;
    }
    setMe(customerSession.customer());
    api.customerMe().then(setMe).catch(() => {});
    api.customerOrders().then(setOrders).catch(() => setOrders([]));
  }, [router]);

  const cancel = async (o: Order) => {
    if (!confirm(`Huỷ đơn ${o.order_id}?`)) return;
    setCancelling(o.order_id);
    try {
      const r = await api.cancelOrder(o.order_id);
      setOrders((prev) => prev?.map((x) => (x.order_id === o.order_id ? r.order : x)) ?? prev);
      toast(r.refund ? `Đã huỷ đơn ${o.order_id}, tiền sẽ được hoàn trong 3–7 ngày làm việc` : `Đã huỷ đơn ${o.order_id}`);
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Chưa huỷ được đơn", "error");
    } finally {
      setCancelling(null);
    }
  };

  const logout = () => {
    customerSession.clear();
    setMe(null);
    setPortal(true);
  };

  if (portal) return <AccountPortal />;

  if (!me) return <div className="mx-auto max-w-3xl space-y-4"><div className="skeleton h-28" /><div className="skeleton h-64" /></div>;

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <section className="flex flex-wrap items-center gap-4 border-b border-rule pb-5 animate-fade-up">
        <Avatar name={me.name} size="size-10" className="text-[13px]" />
        <div className="min-w-0 flex-1">
          <div className="text-[12px] text-muted">Tài khoản khách hàng · <span className="num">{me.customer_id}</span></div>
          <h1 className="mt-0.5 text-[20px] font-semibold tracking-[-0.01em]">{me.name}</h1>
          <div className="num mt-0.5 text-[12px] text-muted">
            {me.phone}
            {me.email ? ` · ${me.email}` : ""}
          </div>
        </div>
        <div className="flex gap-2">
          <Link href="/chat" className="btn-primary">
            <ChatIcon className="size-4" /> Chat với cửa hàng
          </Link>
          <button onClick={logout} className="btn-ghost">
            Đăng xuất
          </button>
        </div>
      </section>

      <section className="animate-fade-up [animation-delay:100ms]">
        <h2 className="section-head mb-2">Đơn hàng của tôi</h2>
        {orders === null ? (
          <div className="space-y-3 p-6">{[0, 1].map((i) => <div key={i} className="skeleton h-16" />)}</div>
        ) : orders.length === 0 ? (
          <div className="py-10 text-[13px] text-muted">
            Chưa có đơn hàng nào.{" "}
            <Link href="/shop" className="font-medium text-blue-600 hover:underline">
              Mua sắm ngay
            </Link>
          </div>
        ) : (
          <ul className="card divide-y divide-[var(--rule)] overflow-hidden">
            {orders.map((o, i) => (
              <li key={o.order_id} className="animate-fade-up" style={{ animationDelay: `${i * 50}ms` }}>
                <button onClick={() => setOpen(open === o.order_id ? null : o.order_id)} className="row-hover flex w-full flex-wrap items-center gap-3 px-4 py-3 text-left">
                  <span className="num text-sm font-semibold">{o.order_id}</span>
                  <Badge tone={ORDER_STATUS[o.status]?.tone ?? "slate"} dot={o.status === "shipping"}>
                    {ORDER_STATUS[o.status]?.label ?? o.status}
                  </Badge>
                  {o.bank && <Badge tone="amber">Chờ chuyển khoản</Badge>}
                  {o.payment && o.payment_status === "awaiting_payment" && o.status !== "cancelled" && <Badge tone="amber">Chờ thanh toán</Badge>}
                  <span className="min-w-0 flex-1 truncate text-sm text-muted">
                    {o.items.map((it) => `${it.name} ×${it.qty}`).join(", ")}
                  </span>
                  <span className="font-medium tabular-nums">{vnd(o.total)}</span>
                </button>
                {open === o.order_id && (
                  <div className="space-y-3 border-t border-rule bg-[var(--panel)] px-4 py-3 text-[13px]">
                    <div className="text-muted">
                      Đặt {fmtTime(o.created_at)} · {PAYMENT[o.payment_method] ?? o.payment_method}
                      {o.payment_status === "paid" ? " · đã thanh toán" : ""}
                      {o.carrier ? ` · ${o.carrier}${o.tracking_no ? ` (${o.tracking_no})` : ""}` : ""}
                    </div>
                    {o.recipient_name && (
                      <div className="text-muted">
                        Giao tới {o.recipient_name} · {o.recipient_phone} · {o.shipping_address}
                        {o.estimated_delivery && o.status !== "cancelled" && o.status !== "delivered"
                          ? ` · dự kiến ${new Date(o.estimated_delivery).toLocaleDateString("vi-VN")}`
                          : ""}
                      </div>
                    )}
                    {o.bank && <BankBox bank={o.bank} />}
                    <PayBox order={o} compact />
                    {o.status === "confirmed" && (
                      <button onClick={() => cancel(o)} disabled={cancelling === o.order_id} className="btn-ghost h-8 px-3 text-[12.5px] text-rose-600 disabled:opacity-50">
                        {cancelling === o.order_id ? "Đang huỷ…" : "Huỷ đơn"}
                      </button>
                    )}
                    <ol className="relative ml-1 space-y-2 border-l border-[var(--rule-strong)] pl-4">
                      {o.tracking_events.map((ev, j) => (
                        <li key={j}>
                          <span className="absolute -left-[3.5px] mt-1.5 size-1.5 rounded-full bg-[var(--active)]" />
                          <span className="font-medium">{ev.event}</span> <span className="text-muted">· {fmtTime(ev.time)}</span>
                        </li>
                      ))}
                    </ol>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
