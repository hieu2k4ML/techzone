"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/Badge";
import { CloseIcon, PlusIcon } from "@/components/icons";
import { Avatar, Modal, useToast } from "@/components/ui";
import { api, ApiError, fmtTime, vnd } from "@/lib/api";
import { ORDER_STATUS, PAYMENT } from "@/lib/orders";
import type { Customer, Order, OrderStatus, Product } from "@/lib/types";

// Đơn hàng thật: nhân viên tạo cho khách đã đăng ký (theo SĐT), giá lấy từ danh mục; cập nhật trạng thái giao hàng.

export function OrdersPanel() {
  const toast = useToast();
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [creating, setCreating] = useState(false);
  const [shipping, setShipping] = useState<Order | null>(null);

  const load = useCallback(() => {
    api.orders().then(setOrders).catch((e: ApiError) => toast(e.message, "error"));
    api.customers().then(setCustomers).catch(() => {});
  }, [toast]);
  useEffect(load, [load]);

  const name = (cid: string) => customers.find((c) => c.customer_id === cid)?.name ?? cid;

  const setStatus = async (o: Order, status: OrderStatus, extra: { carrier?: string; tracking_no?: string } = {}) => {
    if (status === "cancelled" && !confirm(`Huỷ đơn ${o.order_id}?`)) return;
    try {
      await api.updateOrder(o.order_id, { status, ...extra });
      toast(`${o.order_id}: ${ORDER_STATUS[status].label}`);
      setShipping(null);
      load();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Cập nhật thất bại", "error");
    }
  };

  const confirmPaid = async (o: Order) => {
    if (!confirm(`Xác nhận đã nhận ${vnd(o.total)} chuyển khoản cho đơn ${o.order_id}?`)) return;
    try {
      await api.confirmPayment(o.order_id);
      toast(`${o.order_id}: đã nhận thanh toán`);
      load();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Cập nhật thất bại", "error");
    }
  };

  return (
    <div className="p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="text-sm text-muted">Đơn của khách đã đăng ký tài khoản. Bot tra cứu, hoàn tiền dựa trên các đơn này.</div>
        <button onClick={() => setCreating(true)} className="btn-primary">
          <PlusIcon className="size-4" /> Tạo đơn
        </button>
      </div>

      {orders === null ? (
        <div className="space-y-3">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-14" />)}</div>
      ) : orders.length === 0 ? (
        <div className="py-12 text-center text-[13px] text-muted">Chưa có đơn hàng. Bấm &quot;Tạo đơn&quot; để tạo đơn cho khách đã đăng ký.</div>
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="panel border-b border-rule text-left">
              {["Mã", "Khách", "Sản phẩm", "Tổng", "Ngày đặt", "Trạng thái", ""].map((h) => (
                <th key={h} className="whitespace-nowrap px-3 py-2 text-[12px] font-medium text-muted">{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {orders.map((o, i) => (
              <tr key={o.order_id} className="row-hover border-b border-rule align-top last:border-0"
                  style={{ animationDelay: `${Math.min(i, 12) * 35}ms` }}>
                <td className="px-3 py-2.5 num text-xs font-semibold">{o.order_id}</td>
                <td className="px-3 py-2.5">{name(o.customer_id)}<div className="text-xs text-muted">{o.customer_id}</div></td>
                <td className="max-w-xs px-3 py-2.5 text-muted">{o.items.map((it) => `${it.name} ×${it.qty}`).join(", ")}</td>
                <td className="px-3 py-2.5 font-medium tabular-nums">{vnd(o.total)}</td>
                <td className="whitespace-nowrap px-3 py-2.5 text-xs text-muted">{fmtTime(o.created_at)}</td>
                <td className="px-3 py-2.5">
                  <Badge tone={ORDER_STATUS[o.status]?.tone ?? "slate"} dot={o.status === "shipping"}>{ORDER_STATUS[o.status]?.label ?? o.status}</Badge>
                  {o.carrier && <div className="mt-1 text-xs text-muted">{o.carrier}{o.tracking_no ? ` · ${o.tracking_no}` : ""}</div>}
                  {o.payment_status === "awaiting_payment" && o.status !== "cancelled" && (
                    <div className="mt-1"><Badge tone="amber">{o.payment_method === "bank_transfer" ? "Chờ chuyển khoản" : `Chờ thanh toán ${PAYMENT[o.payment_method] ?? o.payment_method}`}</Badge></div>
                  )}
                  {o.payment_status === "paid" && (
                    <div className="mt-1">
                      <Badge tone="green">{o.payment_txn ? `Đã thanh toán ${PAYMENT[o.payment_method] ?? ""}` : "Đã thanh toán"}</Badge>
                      {o.payment_provider_txn && <div className="mt-0.5 num text-[11px] text-muted">GD {o.payment_provider_txn}</div>}
                    </div>
                  )}
                  {o.channel === "web_shop" && <div className="mt-1 text-xs text-muted">Khách đặt trên web</div>}
                </td>
                <td className="px-3 py-2.5">
                  <div className="flex flex-wrap gap-1.5">
                    {o.payment_status === "awaiting_payment" && o.status === "confirmed" && (
                      <button
                        onClick={() => confirmPaid(o)}
                        title={o.payment_method === "bank_transfer" ? undefined : "Chỉ dùng khi đã đối soát với cổng thanh toán mà hệ thống chưa nhận được kết quả"}
                        className={o.payment_method === "bank_transfer" ? "btn-primary h-7 px-2.5 text-[12px]" : "btn-ghost h-7 px-2.5 text-[12px]"}
                      >
                        {o.payment_method === "bank_transfer" ? "Đã nhận tiền" : "Đối soát: đã nhận tiền"}
                      </button>
                    )}
                    {o.status === "confirmed" && o.payment_status !== "awaiting_payment" && (
                      <button onClick={() => setShipping(o)} className="btn bg-amber-500 px-2.5 py-1 text-xs text-white hover:bg-amber-400">Giao hàng</button>
                    )}
                    {o.status === "shipping" && (
                      <button onClick={() => setStatus(o, "delivered")} className="btn-primary h-7 px-2.5 text-[12px]">Đã giao</button>
                    )}
                    {(o.status === "confirmed" || o.status === "shipping") && (
                      <button onClick={() => setStatus(o, "cancelled")} className="btn-ghost h-7 px-2.5 text-[12px]">Huỷ</button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <CreateOrderModal open={creating} customers={customers} onClose={() => setCreating(false)} onCreated={() => { setCreating(false); load(); }} />
      <ShipModal order={shipping} onClose={() => setShipping(null)} onSubmit={(carrier, tracking) => shipping && setStatus(shipping, "shipping", { carrier, tracking_no: tracking })} />
    </div>
  );
}

function ShipModal({ order, onClose, onSubmit }: { order: Order | null; onClose: () => void; onSubmit: (carrier: string, tracking: string) => void }) {
  const [carrier, setCarrier] = useState("GHN");
  const [tracking, setTracking] = useState("");
  useEffect(() => setTracking(""), [order]);
  if (!order) return null;
  return (
    <Modal open onClose={onClose} title={`Giao đơn ${order.order_id}`}>
      <form onSubmit={(e) => { e.preventDefault(); onSubmit(carrier, tracking.trim()); }} className="space-y-3">
        <label className="block">
          <span className="mb-1.5 block text-sm font-medium">Đơn vị vận chuyển</span>
          <select value={carrier} onChange={(e) => setCarrier(e.target.value)} className="field">
            {["GHN", "GHTK", "Viettel Post", "J&T Express", "Giao nội bộ TechZone"].map((c) => <option key={c}>{c}</option>)}
          </select>
        </label>
        <label className="block">
          <span className="mb-1.5 block text-sm font-medium">Mã vận đơn (nếu có)</span>
          <input value={tracking} onChange={(e) => setTracking(e.target.value)} maxLength={40} className="field num" />
        </label>
        <div className="flex justify-end gap-2 pt-2">
          <button type="button" onClick={onClose} className="btn-ghost">Huỷ</button>
          <button type="submit" className="btn-primary">Chuyển sang đang giao</button>
        </div>
      </form>
    </Modal>
  );
}

function CreateOrderModal({ open, customers, onClose, onCreated }: { open: boolean; customers: Customer[]; onClose: () => void; onCreated: () => void }) {
  const toast = useToast();
  const [products, setProducts] = useState<Product[]>([]);
  const [phone, setPhone] = useState("");
  const [address, setAddress] = useState("");
  const [payment, setPayment] = useState("COD");
  const [items, setItems] = useState<{ sku: string; qty: number }[]>([{ sku: "", qty: 1 }]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    api.products().then(setProducts).catch(() => {});
    setPhone(""); setAddress(""); setPayment("COD"); setItems([{ sku: "", qty: 1 }]); setError(null);
  }, [open]);

  const customer = customers.find((c) => c.phone === phone.replace(/\D/g, "").replace(/^84/, "0"));
  const subtotal = useMemo(() => items.reduce((sum, it) => sum + (products.find((p) => p.sku === it.sku)?.price ?? 0) * it.qty, 0), [items, products]);
  const fee = subtotal >= 1_000_000 || subtotal === 0 ? 0 : 30_000;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    const valid = items.filter((it) => it.sku);
    if (!valid.length) return setError("Chọn ít nhất một sản phẩm");
    setBusy(true);
    try {
      const o = await api.createOrder({ customer_phone: phone.replace(/[\s.-]/g, ""), items: valid, shipping_address: address.trim(), payment_method: payment });
      toast(`Đã tạo đơn ${o.order_id} (${vnd(o.total)})`);
      onCreated();
    } catch (err) {
      setError(err instanceof ApiError ? (err.status === 422 ? "Kiểm tra lại số điện thoại và địa chỉ giao hàng" : err.message) : "Tạo đơn thất bại");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={open} onClose={onClose} title="Tạo đơn hàng">
      <form onSubmit={submit} className="space-y-3">
        <label className="block">
          <span className="mb-1.5 block text-sm font-medium">SĐT tài khoản khách</span>
          <input value={phone} onChange={(e) => setPhone(e.target.value)} required inputMode="tel" list="customer-phones" className="field" autoFocus />
          <datalist id="customer-phones">
            {customers.map((c) => <option key={c.customer_id} value={c.phone}>{c.name}</option>)}
          </datalist>
          {phone.length >= 9 && (
            <span className={`mt-1 flex items-center gap-2 text-xs ${customer ? "text-emerald-600" : "text-rose-600"}`}>
              {customer ? <><Avatar name={customer.name} size="size-5" className="text-[8px]" /> {customer.name} ({customer.customer_id})</> : "Chưa có tài khoản với SĐT này"}
            </span>
          )}
        </label>
        <div>
          <span className="mb-1.5 block text-sm font-medium">Sản phẩm</span>
          <div className="space-y-2">
            {items.map((it, i) => (
              <div key={i} className="flex gap-2">
                <select value={it.sku} onChange={(e) => setItems(items.map((x, j) => (j === i ? { ...x, sku: e.target.value } : x)))} className="field min-w-0 flex-1">
                  <option value="">Chọn sản phẩm...</option>
                  {products.map((p) => <option key={p.sku} value={p.sku}>{p.name} · {vnd(p.price)}</option>)}
                </select>
                <input type="number" min={1} max={20} value={it.qty} onChange={(e) => setItems(items.map((x, j) => (j === i ? { ...x, qty: Math.max(1, Number(e.target.value) || 1) } : x)))} className="field w-20" />
                {items.length > 1 && (
                  <button type="button" onClick={() => setItems(items.filter((_, j) => j !== i))} className="rounded-lg px-2 text-muted hover:text-rose-600" aria-label="Bỏ">
                    <CloseIcon className="size-4" />
                  </button>
                )}
              </div>
            ))}
          </div>
          <button type="button" onClick={() => setItems([...items, { sku: "", qty: 1 }])} className="mt-2 text-xs font-semibold text-brand-600 hover:underline">+ Thêm sản phẩm</button>
        </div>
        <label className="block">
          <span className="mb-1.5 block text-sm font-medium">Địa chỉ giao hàng</span>
          <input value={address} onChange={(e) => setAddress(e.target.value)} required minLength={5} maxLength={300} className="field" />
        </label>
        <label className="block">
          <span className="mb-1.5 block text-sm font-medium">Thanh toán</span>
          <select value={payment} onChange={(e) => setPayment(e.target.value)} className="field">
            {Object.entries(PAYMENT).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <div className="rounded-[6px] border border-rule bg-[var(--panel)] p-3 text-[13px]">
          <div className="flex justify-between"><span className="text-muted">Tạm tính</span><span className="tabular-nums">{vnd(subtotal)}</span></div>
          <div className="flex justify-between"><span className="text-muted">Phí giao hàng</span><span className="tabular-nums">{vnd(fee)}</span></div>
          <div className="mt-1 flex justify-between font-medium"><span>Tổng</span><span className="tabular-nums">{vnd(subtotal + fee)}</span></div>
        </div>
        {error && <div className="flex items-center gap-2 text-[13px] before:size-1.5 before:shrink-0 before:rounded-full before:bg-red-500 before:content-['']">{error}</div>}
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} className="btn-ghost">Huỷ</button>
          <button type="submit" disabled={busy || !customer} className="btn-primary">{busy ? "Đang tạo..." : "Tạo đơn"}</button>
        </div>
      </form>
    </Modal>
  );
}

export function CustomersPanel() {
  const [list, setList] = useState<Customer[] | null>(null);
  useEffect(() => {
    api.customers().then(setList).catch(() => setList([]));
  }, []);
  if (!list) return <div className="space-y-3 p-5">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-12" />)}</div>;
  if (!list.length)
    return <div className="p-12 text-center text-sm text-muted">Chưa có khách hàng nào đăng ký. Khách tạo tài khoản ở trang /account/register.</div>;
  return (
    <ul className="divide-y divide-slate-200/70 p-2 dark:divide-white/5">
      {list.map((c, i) => (
        <li key={c.customer_id} className="flex flex-wrap items-center gap-3 px-3 py-3 animate-fade-up" style={{ animationDelay: `${Math.min(i, 12) * 35}ms` }}>
          <Avatar name={c.name} />
          <div className="min-w-0 flex-1">
            <div className="font-medium">{c.name}</div>
            <div className="text-xs text-muted">{c.phone}{c.email ? ` · ${c.email}` : ""}</div>
          </div>
          <span className="num text-xs text-muted">{c.customer_id}</span>
          <span className="text-xs text-muted">đăng ký {fmtTime(c.created_at)}</span>
        </li>
      ))}
    </ul>
  );
}
