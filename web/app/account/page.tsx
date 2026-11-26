"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { AccountPortal } from "@/components/AccountPortal";
import { Badge } from "@/components/Badge";
import { ChatIcon } from "@/components/icons";
import { Avatar } from "@/components/ui";
import { api, customerSession, fmtTime, vnd } from "@/lib/api";
import { ORDER_STATUS } from "@/lib/orders";
import type { Customer, Order } from "@/lib/types";

export default function AccountPage() {
  const router = useRouter();
  const [me, setMe] = useState<Customer | null>(null);
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [portal, setPortal] = useState(false);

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
            Chưa có đơn hàng nào. Đơn mua tại cửa hàng hoặc qua nhân viên sẽ hiện ở đây.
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
                  <span className="min-w-0 flex-1 truncate text-sm text-muted">
                    {o.items.map((it) => `${it.name} ×${it.qty}`).join(", ")}
                  </span>
                  <span className="font-medium tabular-nums">{vnd(o.total)}</span>
                </button>
                {open === o.order_id && (
                  <div className="space-y-3 border-t border-rule bg-[var(--panel)] px-4 py-3 text-[13px]">
                    <div className="text-muted">
                      Đặt {fmtTime(o.created_at)} · {o.payment_method}
                      {o.carrier ? ` · ${o.carrier}${o.tracking_no ? ` (${o.tracking_no})` : ""}` : ""}
                    </div>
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
