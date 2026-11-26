"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { usePathname } from "next/navigation";
import {
  Gift,
  Headphones,
  Laptop,
  Minus,
  Package,
  Plus,
  ShoppingBag,
  Smartphone,
  Tablet,
  Trash2,
  Truck,
  Watch,
  X,
  type LucideIcon,
} from "lucide-react";
import { API_URL, vnd } from "@/lib/api";
import { cart, MAX_QTY, useCart } from "@/lib/cart";
import { DeviceArt } from "./DeviceArt";

export const CATEGORY: Record<string, { label: string; icon: LucideIcon; tint: string }> = {
  phone: { label: "Điện thoại", icon: Smartphone, tint: "from-blue-50 to-indigo-50 text-blue-600 dark:from-blue-500/10 dark:to-indigo-500/10 dark:text-blue-300" },
  laptop: { label: "Laptop", icon: Laptop, tint: "from-slate-50 to-slate-100 text-slate-700 dark:from-white/5 dark:to-white/[0.08] dark:text-slate-200" },
  tablet: { label: "Máy tính bảng", icon: Tablet, tint: "from-violet-50 to-fuchsia-50 text-violet-600 dark:from-violet-500/10 dark:to-fuchsia-500/10 dark:text-violet-300" },
  audio: { label: "Âm thanh", icon: Headphones, tint: "from-amber-50 to-orange-50 text-amber-600 dark:from-amber-500/10 dark:to-orange-500/10 dark:text-amber-300" },
  watch: { label: "Đồng hồ", icon: Watch, tint: "from-emerald-50 to-teal-50 text-emerald-600 dark:from-emerald-500/10 dark:to-teal-500/10 dark:text-emerald-300" },
  accessory: { label: "Phụ kiện", icon: Package, tint: "from-sky-50 to-cyan-50 text-sky-600 dark:from-sky-500/10 dark:to-cyan-500/10 dark:text-sky-300" },
  software: { label: "Phần mềm", icon: Package, tint: "from-slate-50 to-slate-100 text-slate-500 dark:from-white/5 dark:to-white/[0.08]" },
  gift_card: { label: "Thẻ quà tặng", icon: Gift, tint: "from-rose-50 to-pink-50 text-rose-600 dark:from-rose-500/10 dark:to-pink-500/10 dark:text-rose-300" },
};
export const catOf = (c: string) => CATEGORY[c] ?? CATEGORY.accessory;

export const mediaUrl = (path: string) => (/^https?:\/\//.test(path) ? path : `${API_URL}${path}`);

// Ảnh sản phẩm: ảnh thật đã tải lên nếu có, không thì ảnh minh hoạ SVG theo dạng thiết bị (DeviceArt)
export function ProductArt({
  category,
  brand,
  sku,
  name,
  image,
  size = "md",
}: {
  category: string;
  brand?: string;
  sku?: string;
  name?: string;
  image?: string | null;
  size?: "sm" | "md" | "lg";
}) {
  const [broken, setBroken] = useState(false);
  const c = catOf(category);
  const box = size === "sm" ? "size-12 rounded-lg" : size === "lg" ? "aspect-[4/3] w-full rounded-xl" : "aspect-[4/3] w-full rounded-lg";
  const icon = size === "sm" ? "size-5" : size === "lg" ? "size-16" : "size-11";
  return (
    <div
      className={`relative grid shrink-0 place-items-center overflow-hidden ${box} ${
        image && !broken ? "bg-white ring-1 ring-inset ring-slate-100 dark:bg-white/[0.03] dark:ring-white/5" : sku ? "" : `bg-gradient-to-br ${c.tint}`
      }`}
    >
      {image && !broken ? (
        // eslint-disable-next-line @next/next/no-img-element -- ảnh từ backend /media, kích thước tuỳ ý
        <img src={mediaUrl(image)} alt={name ?? ""} loading="lazy" onError={() => setBroken(true)} className="size-full object-contain p-[6%]" />
      ) : sku ? (
        <DeviceArt sku={sku} category={category} name={name} className="size-full" />
      ) : (
        <c.icon className={icon} strokeWidth={1.5} />
      )}
      {brand && size !== "sm" && (
        <span className="absolute left-2.5 top-2.5 rounded-md bg-white/80 px-1.5 py-0.5 text-[10.5px] font-semibold uppercase tracking-wide text-slate-600 dark:bg-black/30 dark:text-slate-300">
          {brand}
        </span>
      )}
    </div>
  );
}

export function QtyStepper({ value, onChange, max = MAX_QTY, small }: { value: number; onChange: (n: number) => void; max?: number; small?: boolean }) {
  const h = small ? "h-7" : "h-9";
  return (
    <div className={`inline-flex ${h} items-center rounded-lg border border-slate-200 bg-white dark:border-white/10 dark:bg-transparent`}>
      <button onClick={() => onChange(value - 1)} className="grid h-full w-7 place-items-center text-slate-500 transition hover:text-slate-900 dark:hover:text-white" aria-label="Bớt 1">
        <Minus className="size-3.5" />
      </button>
      <span className="w-7 text-center text-[13px] font-medium tabular-nums">{value}</span>
      <button
        onClick={() => onChange(value + 1)}
        disabled={value >= max}
        className="grid h-full w-7 place-items-center text-slate-500 transition hover:text-slate-900 disabled:opacity-30 dark:hover:text-white"
        aria-label="Thêm 1"
      >
        <Plus className="size-3.5" />
      </button>
    </div>
  );
}

export function FreeShipBar({ subtotal, threshold }: { subtotal: number; threshold: number }) {
  const pct = Math.min(100, Math.round((subtotal / threshold) * 100));
  const missing = threshold - subtotal;
  return (
    <div>
      <div className="flex items-center gap-1.5 text-[12.5px] text-slate-600 dark:text-slate-300">
        <Truck className="size-3.5 shrink-0 text-blue-600" />
        {missing > 0 ? (
          <span>
            Mua thêm <b className="tabular-nums">{vnd(missing)}</b> để được miễn phí giao hàng
          </span>
        ) : (
          <span className="font-medium text-emerald-700 dark:text-emerald-400">Đơn của anh/chị được miễn phí giao hàng tiêu chuẩn</span>
        )}
      </div>
      <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-white/10">
        <div className={`h-full rounded-full transition-all duration-500 ${missing > 0 ? "bg-blue-600" : "bg-emerald-500"}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ ngăn giỏ hàng (mở từ mọi trang)
export const openCart = () => window.dispatchEvent(new Event("techzone-open-cart"));
export const FREE_SHIP_FROM = 1_000_000; // khớp app/checkout.py; trang thanh toán dùng giá trị server trả về

export function CartDrawer() {
  const [open, setOpen] = useState(false);
  const [mounted, setMounted] = useState(false);
  const { lines, count, subtotal } = useCart();
  const pathname = usePathname();

  useEffect(() => {
    setMounted(true);
    const show = () => setOpen(true);
    window.addEventListener("techzone-open-cart", show);
    return () => window.removeEventListener("techzone-open-cart", show);
  }, []);
  useEffect(() => setOpen(false), [pathname]);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  if (!mounted || !open) return null;
  return createPortal(
    <div className="fixed inset-0 z-50">
      <div className="absolute inset-0 bg-slate-900/30 animate-fade-up [animation-duration:120ms]" onClick={() => setOpen(false)} />
      <aside
        role="dialog"
        aria-modal
        aria-label="Giỏ hàng"
        className="absolute inset-y-0 right-0 flex w-full max-w-[420px] flex-col bg-white shadow-2xl animate-slide-in-right dark:bg-[#111316]"
      >
        <header className="flex items-center gap-2 border-b border-slate-100 px-5 py-4 dark:border-white/5">
          <ShoppingBag className="size-4.5 text-blue-600" />
          <h2 className="text-[15px] font-semibold text-slate-900 dark:text-slate-100">Giỏ hàng</h2>
          <span className="text-[13px] text-slate-400 tabular-nums">{count} sản phẩm</span>
          <button onClick={() => setOpen(false)} className="ml-auto rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-white/5" aria-label="Đóng">
            <X className="size-4" />
          </button>
        </header>

        {lines.length === 0 ? (
          <div className="grid flex-1 place-items-center p-8 text-center">
            <div>
              <span className="mx-auto grid size-12 place-items-center rounded-full bg-slate-100 text-slate-400 dark:bg-white/5">
                <ShoppingBag className="size-5" />
              </span>
              <div className="mt-3 text-[14px] font-medium text-slate-800 dark:text-slate-100">Giỏ hàng đang trống</div>
              <Link href="/shop" className="mt-3 inline-flex h-9 items-center rounded-lg bg-blue-600 px-4 text-[13px] font-medium text-white hover:bg-blue-700">
                Xem sản phẩm
              </Link>
            </div>
          </div>
        ) : (
          <>
            <div className="border-b border-slate-100 px-5 py-3 dark:border-white/5">
              <FreeShipBar subtotal={subtotal} threshold={FREE_SHIP_FROM} />
            </div>
            <ul className="scroll-thin min-h-0 flex-1 divide-y divide-slate-100 overflow-y-auto px-5 dark:divide-white/5">
              {lines.map((l) => (
                <li key={l.sku} className="flex gap-3 py-4">
                  <ProductArt category={l.category} sku={l.sku} name={l.name} image={l.image} size="sm" />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-start gap-2">
                      <div className="min-w-0 flex-1 text-[13.5px] font-medium leading-snug text-slate-900 dark:text-slate-100">{l.name}</div>
                      <button onClick={() => cart.remove(l.sku)} className="rounded p-0.5 text-slate-300 hover:text-rose-600" aria-label={`Xoá ${l.name}`}>
                        <Trash2 className="size-3.5" />
                      </button>
                    </div>
                    <div className="mt-2 flex items-center justify-between">
                      <QtyStepper small value={l.qty} onChange={(n) => cart.setQty(l.sku, n)} />
                      <span className="text-[13.5px] font-semibold tabular-nums text-slate-900 dark:text-slate-100">{vnd(l.price * l.qty)}</span>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
            <footer className="space-y-3 border-t border-slate-100 px-5 py-4 dark:border-white/5">
              <div className="flex items-baseline justify-between">
                <span className="text-[13px] text-slate-500">Tạm tính</span>
                <span className="text-[18px] font-semibold tabular-nums text-slate-900 dark:text-slate-100">{vnd(subtotal)}</span>
              </div>
              <p className="text-[11.5px] text-slate-400">Phí giao hàng và thời gian giao được tính ở bước thanh toán.</p>
              <Link href="/checkout" className="flex h-11 w-full items-center justify-center rounded-lg bg-blue-600 text-[14px] font-medium text-white transition hover:bg-blue-700">
                Thanh toán
              </Link>
            </footer>
          </>
        )}
      </aside>
    </div>,
    document.body,
  );
}

// Nút giỏ hàng trên thanh điều hướng
export function CartButton() {
  const { count } = useCart();
  return (
    <button onClick={openCart} className="relative flex items-center px-2 text-muted transition-colors hover:text-[var(--ink)]" aria-label={`Giỏ hàng, ${count} sản phẩm`}>
      <ShoppingBag className="size-[17px]" />
      {count > 0 && (
        <span className="absolute right-0 top-2 grid h-4 min-w-4 place-items-center rounded-full bg-blue-600 px-1 text-[10px] font-semibold tabular-nums text-white">
          {count > 99 ? "99+" : count}
        </span>
      )}
    </button>
  );
}
