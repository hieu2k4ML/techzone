"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Banknote, CalendarClock, CheckCircle2, Landmark, Loader2, MessageCircle, ShieldCheck, ShoppingBag, Truck, Zap } from "lucide-react";
import { api, ApiError, customerSession, vnd } from "@/lib/api";
import { cart, useCart } from "@/lib/cart";
import type { Customer, OnlineProvider, Order, PayMethod, Quote, ShopOptions } from "@/lib/types";
import { BankBox } from "@/components/shop/BankBox";
import { ONLINE_ICON, PayBox } from "@/components/shop/PayBox";
import { FreeShipBar, ProductArt } from "@/components/shop/ShopUI";

type Delivery = "standard" | "express";
type Pay = PayMethod;
const ONLINE: OnlineProvider[] = ["vnpay", "momo"];
const isOnline = (p: Pay): p is OnlineProvider => p === "vnpay" || p === "momo";
const ONLINE_DESC: Record<OnlineProvider, string> = {
  vnpay: "Thẻ ATM nội địa, Visa / Master, QR ngân hàng",
  momo: "Quét mã hoặc mở ứng dụng MoMo",
};

const newCheckoutId = () =>
  "chk_" + (typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID().replace(/-/g, "") : Math.random().toString(36).slice(2) + Date.now());

const PHONE_RE = /^(\+?84|0)\d{9,10}$/;
const FIELD =
  "h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-[14px] text-slate-800 outline-none transition placeholder:text-slate-400 focus:border-blue-400 focus:ring-4 focus:ring-blue-500/10 dark:border-white/10 dark:bg-white/5 dark:text-slate-100";

export default function CheckoutPage() {
  const { lines, subtotal } = useCart();
  const [me, setMe] = useState<Customer | null | undefined>(undefined);
  const [opts, setOpts] = useState<ShopOptions | null>(null);
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [city, setCity] = useState("Hà Nội");
  const [address, setAddress] = useState("");
  const [note, setNote] = useState("");
  const [delivery, setDelivery] = useState<Delivery>("standard");
  const [pay, setPay] = useState<Pay>("COD");
  const [base, setBase] = useState<Quote | null>(null); // giao tiêu chuẩn + chuyển khoản: luôn hợp lệ nếu đủ hàng, dùng để biết lựa chọn nào khả dụng
  const [quote, setQuote] = useState<Quote | null>(null);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const [quoting, setQuoting] = useState(false);
  const [placing, setPlacing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [touched, setTouched] = useState(false);
  const [placed, setPlaced] = useState<Order | null>(null);
  const [redirecting, setRedirecting] = useState<string | null>(null); // đang chuyển sang cổng thanh toán
  const checkoutId = useRef<string>("");

  useEffect(() => {
    checkoutId.current = newCheckoutId();
    const c = customerSession.token() ? customerSession.customer() : null;
    setMe(c);
    if (c) {
      setName(c.name);
      setPhone(c.phone);
    }
    api.shopOptions().then(setOpts).catch(() => {});
  }, []);

  const items = useMemo(() => lines.map((l) => ({ sku: l.sku, qty: l.qty })), [lines]);
  const itemsKey = JSON.stringify(items);

  // Báo giá lại mỗi khi giỏ / khu vực / hình thức giao / thanh toán đổi
  useEffect(() => {
    if (!items.length || placed) return;
    let alive = true;
    setQuoting(true);
    const t = setTimeout(async () => {
      try {
        const b = await api.quote({ items, city, delivery: "standard", payment_method: "bank_transfer" });
        if (!alive) return;
        setBase(b);
        // lựa chọn không còn hợp lệ (vd. đổi sang tỉnh khác khi đang chọn giao nhanh): tự chuyển về lựa chọn hợp lệ
        const d: Delivery = delivery === "express" && !b.express_available ? "standard" : delivery;
        const p: Pay =
          (pay === "COD" && !b.cod_available) || (isOnline(pay) && !b.online_available?.[pay]) ? "bank_transfer" : pay;
        if (d !== delivery) setDelivery(d);
        if (p !== pay) setPay(p);
        const q = d === "standard" && p === "bank_transfer" ? b : await api.quote({ items, city, delivery: d, payment_method: p });
        if (!alive) return;
        setQuote(q);
        setQuoteError(null);
      } catch (e) {
        if (!alive) return;
        setQuote(null);
        setQuoteError(e instanceof ApiError ? e.message : "Không tính được phí, thử lại sau");
      } finally {
        if (alive) setQuoting(false);
      }
    }, 250);
    return () => {
      alive = false;
      clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [itemsKey, city, delivery, pay, placed]);

  const invalid = {
    name: name.trim().length < 2 ? "Nhập họ tên người nhận" : null,
    phone: !PHONE_RE.test(phone.replace(/[\s.-]/g, "")) ? "Số điện thoại chưa đúng" : null,
    address: address.trim().length < 10 ? "Nhập số nhà, đường, phường/xã, quận/huyện" : null,
  };
  const formOk = !invalid.name && !invalid.phone && !invalid.address;

  const submit = async () => {
    setTouched(true);
    setError(null);
    if (!formOk || !quote || placing) return;
    setPlacing(true);
    try {
      const o = await api.placeOrder({
        items,
        city,
        delivery,
        payment_method: pay,
        recipient_name: name.trim(),
        recipient_phone: phone.replace(/[\s.-]/g, ""),
        address: address.trim(),
        note: note.trim() || null,
        checkout_id: checkoutId.current,
      });
      cart.clear();
      if (o.payment_start) {
        // đơn đã tạo + giữ hàng; sang cổng thanh toán, xong cổng đưa khách về /checkout/result
        setRedirecting(opts?.online?.[o.payment_start.provider]?.label ?? "cổng thanh toán");
        window.location.assign(o.payment_start.payment_url);
        return;
      }
      setPlaced(o);
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Chưa đặt được hàng, anh/chị thử lại giúp em.");
    } finally {
      setPlacing(false);
    }
  };

  if (redirecting) {
    return (
      <Shell>
        <div className="mx-auto flex max-w-md flex-col items-center rounded-xl border border-slate-200/80 bg-white p-8 text-center dark:border-white/10 dark:bg-[#111316]">
          <Loader2 className="size-6 animate-spin text-blue-600" />
          <div className="mt-3 text-[15px] font-semibold text-slate-900 dark:text-slate-100">Đang chuyển sang {redirecting}…</div>
          <p className="mt-1 text-[13px] text-slate-500">Đơn hàng đã được tạo và giữ hàng. Hoàn tất thanh toán để cửa hàng giao hàng.</p>
        </div>
      </Shell>
    );
  }
  if (placed) return <Success order={placed} />;
  if (me === undefined) return <Shell><div className="h-64 animate-pulse rounded-xl bg-slate-100 dark:bg-white/5" /></Shell>;

  if (!lines.length) {
    return (
      <Shell>
        <div className="mx-auto max-w-md rounded-xl border border-slate-200/80 bg-white p-8 text-center dark:border-white/10 dark:bg-[#111316]">
          <ShoppingBag className="mx-auto size-6 text-slate-300" />
          <div className="mt-3 text-[15px] font-semibold text-slate-900 dark:text-slate-100">Giỏ hàng đang trống</div>
          <Link href="/shop" className="mt-4 inline-flex h-9 items-center rounded-lg bg-blue-600 px-4 text-[13px] font-medium text-white hover:bg-blue-700">
            Tiếp tục mua sắm
          </Link>
        </div>
      </Shell>
    );
  }

  if (!me) {
    return (
      <Shell>
        <div className="mx-auto max-w-md rounded-xl border border-slate-200/80 bg-white p-8 text-center dark:border-white/10 dark:bg-[#111316]">
          <div className="text-[16px] font-semibold text-slate-900 dark:text-slate-100">Đăng nhập để đặt hàng</div>
          <p className="mt-1.5 text-[13.5px] text-slate-500">
            Giỏ hàng của anh/chị vẫn được giữ. Đơn đặt bằng tài khoản sẽ theo dõi được trong trang Tài khoản và trong khung chat.
          </p>
          <div className="mt-5 flex justify-center gap-2">
            <Link href="/account/login?next=/checkout" className="inline-flex h-10 items-center rounded-lg bg-blue-600 px-5 text-[13.5px] font-medium text-white hover:bg-blue-700">
              Đăng nhập
            </Link>
            <Link href="/account/register?next=/checkout" className="inline-flex h-10 items-center rounded-lg border border-slate-200 bg-white px-5 text-[13.5px] font-medium text-slate-700 hover:bg-slate-50 dark:border-white/10 dark:bg-transparent dark:text-slate-200">
              Đăng ký
            </Link>
          </div>
        </div>
      </Shell>
    );
  }

  const cities = opts?.cities ?? ["Hà Nội", "TP. Hồ Chí Minh", "Đà Nẵng", "Tỉnh thành khác"];
  const show = (k: keyof typeof invalid) => touched && invalid[k];

  return (
    <Shell>
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-5">
          {/* ---------- người nhận ---------- */}
          <Section step={1} title="Thông tin nhận hàng">
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Họ tên người nhận" error={show("name")}>
                <input value={name} onChange={(e) => setName(e.target.value)} className={FIELD} autoComplete="name" maxLength={80} />
              </Field>
              <Field label="Số điện thoại" error={show("phone")}>
                <input value={phone} onChange={(e) => setPhone(e.target.value)} className={FIELD} autoComplete="tel" inputMode="tel" maxLength={15} />
              </Field>
              <Field label="Khu vực">
                <select value={city} onChange={(e) => setCity(e.target.value)} className={FIELD}>
                  {cities.map((c) => (
                    <option key={c} value={c}>{c}</option>
                  ))}
                </select>
              </Field>
              <Field label="Địa chỉ" error={show("address")}>
                <input
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  placeholder={city === "Tỉnh thành khác" ? "Số nhà, đường, phường/xã, quận/huyện, tỉnh" : "Số nhà, đường, phường/xã, quận/huyện"}
                  className={FIELD}
                  autoComplete="street-address"
                  maxLength={300}
                />
              </Field>
            </div>
            <Field label="Ghi chú cho cửa hàng (không bắt buộc)" className="mt-3">
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Ví dụ: gọi trước khi giao, giao giờ hành chính" className={FIELD} maxLength={300} />
            </Field>
          </Section>

          {/* ---------- giao hàng ---------- */}
          <Section step={2} title="Hình thức giao hàng">
            <div className="grid gap-3 sm:grid-cols-2">
              <Choice
                active={delivery === "standard"}
                onClick={() => setDelivery("standard")}
                icon={Truck}
                title="Giao tiêu chuẩn"
                desc={base ? base.eta_text : "1-2 ngày nội thành, 2-4 ngày tỉnh khác"}
                aside={base ? (base.shipping_fee ? vnd(base.shipping_fee) : "Miễn phí") : ""}
              />
              <Choice
                active={delivery === "express"}
                onClick={() => setDelivery("express")}
                disabled={!!base && !base.express_available}
                icon={Zap}
                title="Giao nhanh 2–4 giờ"
                desc={base && !base.express_available ? base.express_note ?? "" : "Nội thành, hàng có sẵn ở kho gần"}
                aside={`+${vnd(opts?.express_fee ?? 25_000)}`}
              />
            </div>
          </Section>

          {/* ---------- thanh toán ---------- */}
          <Section step={3} title="Thanh toán">
            <div className="grid gap-3 sm:grid-cols-2">
              <Choice
                active={pay === "COD"}
                onClick={() => setPay("COD")}
                disabled={!!base && !base.cod_available}
                icon={Banknote}
                title="Thanh toán khi nhận hàng"
                desc={base && !base.cod_available ? "Không áp dụng cho đơn từ 50.000.000đ" : "Được đồng kiểm trước khi trả tiền"}
              />
              {ONLINE.filter((k) => opts?.online?.[k]?.available).map((k) => {
                const m = opts!.online[k];
                const off = !!base && !base.online_available?.[k];
                return (
                  <Choice
                    key={k}
                    active={pay === k}
                    onClick={() => setPay(k)}
                    disabled={off}
                    icon={ONLINE_ICON[k]}
                    title={m.label}
                    desc={off ? `Chỉ nhận đơn từ ${vnd(m.min_amount)} đến ${vnd(m.max_amount)}` : ONLINE_DESC[k]}
                    aside={m.sandbox ? "Thử nghiệm" : undefined}
                  />
                );
              })}
              <Choice
                active={pay === "bank_transfer"}
                onClick={() => setPay("bank_transfer")}
                icon={Landmark}
                title="Chuyển khoản ngân hàng"
                desc="Cửa hàng xác nhận thủ công, giao sau khi nhận tiền"
              />
            </div>
            {isOnline(pay) && (
              <p className="mt-3 flex items-center gap-1.5 text-[12px] text-slate-500">
                <ShieldCheck className="size-3.5 shrink-0 text-blue-600" />
                Bấm đặt hàng để chuyển sang {opts?.online?.[pay]?.label}. Cửa hàng không lưu thông tin thẻ / ví của anh/chị.
              </p>
            )}
          </Section>
        </div>

        {/* ---------- tóm tắt đơn ---------- */}
        <aside className="rounded-xl border border-slate-200/80 bg-white shadow-[0_1px_3px_rgba(0,0,0,0.04)] lg:sticky lg:top-16 dark:border-white/10 dark:bg-[#111316]">
          <div className="border-b border-slate-100 px-5 py-4 dark:border-white/5">
            <h2 className="text-[15px] font-semibold text-slate-900 dark:text-slate-100">Đơn hàng</h2>
          </div>
          <ul className="scroll-thin max-h-72 divide-y divide-slate-100 overflow-y-auto px-5 dark:divide-white/5">
            {(quote?.lines ?? lines.map((l) => ({ ...l, unit_price: l.price, line_total: l.price * l.qty }))).map((l) => (
              <li key={l.sku} className="flex items-center gap-3 py-3">
                <ProductArt category={l.category ?? "accessory"} sku={l.sku} name={l.name} image={lines.find((x) => x.sku === l.sku)?.image} size="sm" />
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[13px] font-medium text-slate-800 dark:text-slate-100">{l.name}</div>
                  <div className="text-[12px] text-slate-500 tabular-nums">
                    {l.qty} × {vnd(l.unit_price)}
                  </div>
                </div>
                <span className="text-[13px] font-medium tabular-nums">{vnd(l.line_total)}</span>
              </li>
            ))}
          </ul>
          <div className="space-y-2 border-t border-slate-100 px-5 py-4 text-[13.5px] dark:border-white/5">
            <FreeShipBar subtotal={quote?.subtotal ?? subtotal} threshold={quote?.free_shipping_from ?? opts?.free_shipping_from ?? 1_000_000} />
            <Row label="Tạm tính" value={vnd(quote?.subtotal ?? subtotal)} />
            <Row label="Phí giao hàng" value={quote ? (quote.shipping_fee ? vnd(quote.shipping_fee) : "Miễn phí") : "—"} />
            <div className="flex items-baseline justify-between border-t border-slate-100 pt-3 dark:border-white/5">
              <span className="font-medium text-slate-700 dark:text-slate-200">Tổng cộng</span>
              <span className="flex items-center gap-2 text-[20px] font-semibold tabular-nums text-slate-900 dark:text-slate-100">
                {quoting && <Loader2 className="size-4 animate-spin text-slate-400" />}
                {quote ? vnd(quote.total) : "—"}
              </span>
            </div>
            {quote && (
              <div className="flex items-center gap-1.5 text-[12.5px] text-slate-500">
                <CalendarClock className="size-3.5" /> Dự kiến giao: {quote.eta_text}
              </div>
            )}
            {quoteError && <div className="rounded-lg bg-rose-50 px-3 py-2 text-[12.5px] text-rose-700 dark:bg-rose-500/10 dark:text-rose-300">{quoteError}</div>}
            {error && <div className="rounded-lg bg-rose-50 px-3 py-2 text-[12.5px] text-rose-700 dark:bg-rose-500/10 dark:text-rose-300">{error}</div>}
            {touched && !formOk && <div className="text-[12.5px] text-rose-600">Vui lòng điền đủ thông tin nhận hàng.</div>}
            <button
              onClick={submit}
              disabled={placing || !quote || quoting}
              className="mt-1 inline-flex h-11 w-full items-center justify-center gap-2 rounded-lg bg-blue-600 text-[14px] font-medium text-white transition hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-blue-600/50"
            >
              {placing && <Loader2 className="size-4 animate-spin" />}
              {placing
                ? "Đang đặt hàng…"
                : quote
                  ? `${isOnline(pay) ? "Đặt hàng và thanh toán" : "Đặt hàng"} · ${vnd(quote.total)}`
                  : "Đặt hàng"}
            </button>
            <p className="text-center text-[11.5px] text-slate-400">Giá và phí được tính lại khi đặt. Đơn chưa giao có thể tự huỷ trong trang Tài khoản.</p>
          </div>
        </aside>
      </div>
    </Shell>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="-mx-4 -my-6 min-h-[calc(100dvh-3rem)] bg-[#F8FAFC] px-4 py-8 sm:-mx-6 sm:px-6 dark:bg-[var(--paper)]">
      <div className="mx-auto max-w-[1160px]">
        <Link href="/shop" className="inline-flex items-center gap-1.5 text-[13px] font-medium text-slate-500 hover:text-blue-600">
          <ArrowLeft className="size-4" /> Tiếp tục mua sắm
        </Link>
        <h1 className="mb-6 mt-2 text-[26px] font-semibold tracking-[-0.02em] text-slate-900 dark:text-slate-100">Thanh toán</h1>
        {children}
      </div>
    </div>
  );
}

function Section({ step, title, children }: { step: number; title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-200/80 bg-white p-5 shadow-[0_1px_3px_rgba(0,0,0,0.04)] dark:border-white/10 dark:bg-[#111316]">
      <h2 className="mb-4 flex items-center gap-2.5 text-[15px] font-semibold text-slate-900 dark:text-slate-100">
        <span className="grid size-6 place-items-center rounded-full bg-blue-50 text-[12px] font-semibold text-blue-700 ring-1 ring-blue-100 dark:bg-blue-500/10 dark:text-blue-300 dark:ring-blue-500/20">{step}</span>
        {title}
      </h2>
      {children}
    </section>
  );
}

function Field({ label, error, className = "", children }: { label: string; error?: string | false | null; className?: string; children: React.ReactNode }) {
  return (
    <label className={`block ${className}`}>
      <span className="mb-1.5 block text-[12.5px] font-medium text-slate-600 dark:text-slate-300">{label}</span>
      {children}
      {error && <span className="mt-1 block text-[12px] text-rose-600">{error}</span>}
    </label>
  );
}

function Choice({
  active,
  onClick,
  disabled,
  icon: Icon,
  title,
  desc,
  aside,
}: {
  active: boolean;
  onClick: () => void;
  disabled?: boolean;
  icon: typeof Truck;
  title: string;
  desc: string;
  aside?: string;
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={active}
      onClick={onClick}
      disabled={disabled}
      className={`flex items-start gap-3 rounded-lg border p-3.5 text-left transition disabled:cursor-not-allowed disabled:opacity-55 ${
        active
          ? "border-blue-500 bg-blue-50/50 ring-4 ring-blue-500/10 dark:bg-blue-500/10"
          : "border-slate-200 bg-white hover:border-slate-300 dark:border-white/10 dark:bg-transparent"
      }`}
    >
      <span className={`grid size-8 shrink-0 place-items-center rounded-lg ${active ? "bg-blue-600 text-white" : "bg-slate-100 text-slate-500 dark:bg-white/5"}`}>
        <Icon className="size-4" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-baseline justify-between gap-2">
          <span className="text-[13.5px] font-semibold text-slate-900 dark:text-slate-100">{title}</span>
          {aside && <span className="shrink-0 text-[12.5px] font-medium tabular-nums text-slate-600 dark:text-slate-300">{aside}</span>}
        </span>
        <span className="mt-0.5 block text-[12px] leading-snug text-slate-500">{desc}</span>
      </span>
    </button>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between">
      <span className="text-slate-500">{label}</span>
      <span className="tabular-nums text-slate-800 dark:text-slate-100">{value}</span>
    </div>
  );
}

// ------------------------------------------------------------------ đặt hàng thành công
function Success({ order: o }: { order: Order }) {
  return (
    <Shell>
      <div className="mx-auto max-w-2xl rounded-xl border border-slate-200/80 bg-white p-6 shadow-[0_1px_3px_rgba(0,0,0,0.04)] sm:p-8 dark:border-white/10 dark:bg-[#111316]">
        <div className="flex items-start gap-4">
          <span className="grid size-11 shrink-0 place-items-center rounded-full bg-emerald-50 text-emerald-600 ring-1 ring-emerald-100 dark:bg-emerald-500/10 dark:ring-emerald-500/20">
            <CheckCircle2 className="size-6" />
          </span>
          <div className="min-w-0">
            <h2 className="text-[20px] font-semibold text-slate-900 dark:text-slate-100">Đặt hàng thành công</h2>
            <p className="mt-1 text-[13.5px] text-slate-500">
              Mã đơn <b className="font-mono text-slate-800 dark:text-slate-100">{o.order_id}</b> · Tổng {vnd(o.total)}
              {o.estimated_delivery && <> · Dự kiến giao {new Date(o.estimated_delivery).toLocaleDateString("vi-VN")}</>}
            </p>
          </div>
        </div>

        {o.bank && <BankBox bank={o.bank} />}
        <PayBox order={o} />

        <div className="mt-6 grid gap-2 text-[13px] text-slate-600 sm:grid-cols-2 dark:text-slate-300">
          <div className="rounded-lg bg-slate-50 px-3.5 py-2.5 dark:bg-white/5">
            <div className="text-[11.5px] text-slate-400">Giao tới</div>
            {o.recipient_name} · {o.recipient_phone}
            <div className="text-slate-500">{o.shipping_address}</div>
          </div>
          <div className="rounded-lg bg-slate-50 px-3.5 py-2.5 dark:bg-white/5">
            <div className="text-[11.5px] text-slate-400">Sản phẩm</div>
            {o.items.map((it) => (
              <div key={it.sku} className="truncate">
                {it.name} × {it.qty}
              </div>
            ))}
          </div>
        </div>

        <div className="mt-6 flex flex-wrap gap-2">
          <Link href="/account" className="inline-flex h-10 items-center rounded-lg bg-blue-600 px-4 text-[13.5px] font-medium text-white hover:bg-blue-700">
            Theo dõi đơn hàng
          </Link>
          <Link href="/chat" className="inline-flex h-10 items-center gap-1.5 rounded-lg border border-slate-200 px-4 text-[13.5px] font-medium text-slate-700 hover:bg-slate-50 dark:border-white/10 dark:text-slate-200">
            <MessageCircle className="size-4" /> Hỏi về đơn này
          </Link>
          <Link href="/shop" className="inline-flex h-10 items-center px-3 text-[13.5px] font-medium text-slate-500 hover:text-blue-600">
            Tiếp tục mua sắm
          </Link>
        </div>
      </div>
    </Shell>
  );
}
