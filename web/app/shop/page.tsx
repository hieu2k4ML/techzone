"use client";

import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { Check, Search, ShieldCheck, ShoppingBag, Store, Truck, X } from "lucide-react";
import { api, ApiError, vnd } from "@/lib/api";
import { cart, useCart } from "@/lib/cart";
import type { ImageCredit, ShopProduct } from "@/lib/types";
import { CATEGORY, catOf, mediaUrl, openCart, ProductArt, QtyStepper } from "@/components/shop/ShopUI";
import { useToast } from "@/components/ui";

const SPEC_LABEL: Record<string, string> = {
  screen: "Màn hình",
  chip: "Chip",
  cpu: "CPU",
  ram: "RAM",
  storage: "Bộ nhớ",
  battery: "Pin",
  gpu: "Card đồ hoạ",
  weight: "Trọng lượng",
  connectivity: "Kết nối",
  capacity: "Dung lượng",
  power: "Công suất",
  anc: "Chống ồn",
  magsafe: "MagSafe",
  waterproof: "Chống nước",
  material: "Chất liệu",
};
const specLabel = (k: string) => SPEC_LABEL[k] ?? k.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
const SORTS = { featured: "Nổi bật", price_asc: "Giá thấp đến cao", price_desc: "Giá cao đến thấp" } as const;
type Sort = keyof typeof SORTS;

// Dòng tóm tắt trên thẻ: 3 thông số đầu; thông số dạng có/không ("yes") hiện bằng tên thông số
const YES = /^(yes|true|có)$/i;
const NO = /^(no|false|không)$/i;
function summary(p: ShopProduct) {
  return Object.entries(p.specs)
    .filter(([, v]) => !NO.test(v.trim()))
    .map(([k, v]) => (YES.test(v.trim()) ? specLabel(k) : v))
    .slice(0, 3)
    .join(" · ");
}

function stockText(p: ShopProduct) {
  if (!p.orderable) return { text: "Mua tại cửa hàng", tone: "text-slate-500" };
  if (p.in_stock <= 0) return { text: "Tạm hết hàng", tone: "text-rose-600" };
  if (p.in_stock <= 5) return { text: `Chỉ còn ${p.in_stock} chiếc`, tone: "text-amber-600" };
  return { text: "Còn hàng", tone: "text-emerald-600" };
}

export default function ShopPage() {
  const [products, setProducts] = useState<ShopProduct[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cat, setCat] = useState<string>("all");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<Sort>("featured");
  const [detail, setDetail] = useState<ShopProduct | null>(null);
  const { lines } = useCart();
  const toast = useToast();

  useEffect(() => {
    api
      .shopProducts()
      .then((ps) => {
        setProducts(ps);
        cart.sync(ps);
      })
      .catch((e) => setError(e instanceof ApiError ? e.message : "Không tải được sản phẩm"));
  }, []);

  const cats = useMemo(() => {
    const seen = new Map<string, number>();
    for (const p of products ?? []) seen.set(p.category, (seen.get(p.category) ?? 0) + 1);
    return Object.keys(CATEGORY).filter((c) => seen.has(c)).map((c) => ({ key: c, n: seen.get(c)! }));
  }, [products]);

  const shown = useMemo(() => {
    const term = q.trim().toLowerCase();
    const list = (products ?? []).filter(
      (p) =>
        (cat === "all" || p.category === cat) &&
        (!term || [p.name, p.brand, p.sku, ...Object.values(p.specs)].some((v) => v.toLowerCase().includes(term))),
    );
    if (sort === "price_asc") return [...list].sort((a, b) => a.price - b.price);
    if (sort === "price_desc") return [...list].sort((a, b) => b.price - a.price);
    // nổi bật: còn hàng và đặt online được trước
    return [...list].sort((a, b) => Number(b.orderable && b.in_stock > 0) - Number(a.orderable && a.in_stock > 0));
  }, [products, cat, q, sort]);

  const inCart = (sku: string) => lines.find((l) => l.sku === sku)?.qty ?? 0;

  const add = (p: ShopProduct, qty = 1) => {
    if (inCart(p.sku) + qty > p.in_stock) {
      toast(`${p.name} chỉ còn ${p.in_stock} chiếc`, "error");
      return;
    }
    cart.add(p, qty);
    toast(`Đã thêm ${p.name} vào giỏ`);
  };

  return (
    <div className="-mx-4 -my-6 min-h-[calc(100dvh-3rem)] bg-[#F8FAFC] px-4 py-8 sm:-mx-6 sm:px-6 dark:bg-[var(--paper)]">
      <div className="mx-auto max-w-[1160px]">
        {/* ---------- tiêu đề + cam kết ---------- */}
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-[28px] font-semibold tracking-[-0.02em] text-slate-900 dark:text-slate-100">Cửa hàng TechZone</h1>
            <p className="mt-1 text-[14px] text-slate-500">Hàng chính hãng, giá đã gồm VAT. Đặt online, giao tận nơi hoặc nhanh trong 2–4 giờ.</p>
          </div>
          <div className="flex flex-wrap gap-x-5 gap-y-1.5 text-[12.5px] text-slate-600 dark:text-slate-300">
            <span className="inline-flex items-center gap-1.5"><Truck className="size-4 text-blue-600" /> Miễn phí giao từ 1.000.000đ</span>
            <span className="inline-flex items-center gap-1.5"><ShieldCheck className="size-4 text-blue-600" /> Đổi mới 30 ngày nếu lỗi</span>
            <span className="inline-flex items-center gap-1.5"><Store className="size-4 text-blue-600" /> Kho Hà Nội · TP.HCM · Đà Nẵng</span>
          </div>
        </div>

        {/* ---------- bộ lọc ---------- */}
        <div className="sticky top-12 z-20 -mx-4 mt-6 border-b border-slate-200/70 bg-[#F8FAFC]/90 px-4 py-3 backdrop-blur sm:-mx-6 sm:px-6 dark:border-white/5 dark:bg-[var(--paper)]/90">
          <div className="flex flex-wrap items-center gap-3">
            <label className="relative min-w-[220px] flex-1 sm:max-w-xs">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-slate-400" />
              <input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="Tìm iPhone, laptop, tai nghe…"
                className="h-9 w-full rounded-lg border border-slate-200 bg-white pl-9 pr-3 text-[13.5px] outline-none transition placeholder:text-slate-400 focus:border-blue-400 focus:ring-4 focus:ring-blue-500/10 dark:border-white/10 dark:bg-white/5"
              />
            </label>
            <div className="scroll-thin -mx-1 flex flex-1 gap-1.5 overflow-x-auto px-1">
              {[{ key: "all", n: products?.length ?? 0 }, ...cats].map((c) => (
                <button
                  key={c.key}
                  onClick={() => setCat(c.key)}
                  className={`inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-3 text-[12.5px] font-medium transition ${
                    cat === c.key
                      ? "border-blue-600 bg-blue-600 text-white"
                      : "border-slate-200 bg-white text-slate-600 hover:border-blue-300 hover:text-blue-700 dark:border-white/10 dark:bg-transparent dark:text-slate-300"
                  }`}
                >
                  {c.key === "all" ? "Tất cả" : catOf(c.key).label}
                  <span className={`tabular-nums ${cat === c.key ? "text-blue-100" : "text-slate-400"}`}>{c.n}</span>
                </button>
              ))}
            </div>
            <select
              value={sort}
              onChange={(e) => setSort(e.target.value as Sort)}
              aria-label="Sắp xếp"
              className="h-9 rounded-lg border border-slate-200 bg-white px-2.5 text-[13px] text-slate-700 outline-none focus:border-blue-400 dark:border-white/10 dark:bg-white/5 dark:text-slate-200"
            >
              {Object.entries(SORTS).map(([k, v]) => (
                <option key={k} value={k}>{v}</option>
              ))}
            </select>
          </div>
        </div>

        {/* ---------- lưới sản phẩm ---------- */}
        {error && <div className="mt-6 rounded-lg bg-rose-50 px-4 py-3 text-[13px] text-rose-700">{error}</div>}
        <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {products === null &&
            !error &&
            Array.from({ length: 8 }).map((_, i) => (
              <div key={i} className="rounded-xl border border-slate-200/80 bg-white p-3 dark:border-white/10 dark:bg-[#111316]">
                <div className="aspect-[4/3] animate-pulse rounded-lg bg-slate-100 dark:bg-white/5" />
                <div className="mt-3 h-4 w-3/4 animate-pulse rounded bg-slate-100 dark:bg-white/5" />
                <div className="mt-2 h-4 w-1/3 animate-pulse rounded bg-slate-100 dark:bg-white/5" />
              </div>
            ))}
          {shown.map((p) => {
            const st = stockText(p);
            const qty = inCart(p.sku);
            const buyable = p.orderable && p.in_stock > 0;
            return (
              <article
                key={p.sku}
                className="group flex flex-col rounded-xl border border-slate-200/80 bg-white p-3 transition duration-200 hover:-translate-y-px hover:border-slate-300 hover:shadow-md hover:shadow-slate-200/60 dark:border-white/10 dark:bg-[#111316] dark:hover:shadow-none"
              >
                <button onClick={() => setDetail(p)} className="text-left" aria-label={`Xem chi tiết ${p.name}`}>
                  <ProductArt category={p.category} brand={p.brand} sku={p.sku} name={p.name} image={p.images[0]} />
                  <h2 className="mt-3 line-clamp-2 min-h-[2.6em] text-[14px] font-semibold leading-snug text-slate-900 group-hover:text-blue-700 dark:text-slate-100">
                    {p.name}
                  </h2>
                  <p className="mt-1 line-clamp-1 text-[12px] text-slate-500">{summary(p) || catOf(p.category).label}</p>
                </button>
                <div className="mt-auto pt-3">
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-[16px] font-semibold tabular-nums text-slate-900 dark:text-slate-100">{vnd(p.price)}</span>
                    <span className={`text-[11.5px] font-medium ${st.tone}`}>{st.text}</span>
                  </div>
                  <button
                    onClick={() => add(p)}
                    disabled={!buyable}
                    className={`mt-2.5 inline-flex h-9 w-full items-center justify-center gap-1.5 rounded-lg text-[13px] font-medium transition disabled:cursor-not-allowed ${
                      qty
                        ? "border border-blue-200 bg-blue-50 text-blue-700 hover:bg-blue-100 dark:border-blue-500/30 dark:bg-blue-500/10 dark:text-blue-300"
                        : "bg-blue-600 text-white hover:bg-blue-700 disabled:bg-slate-100 disabled:text-slate-400 dark:disabled:bg-white/5"
                    }`}
                  >
                    {qty ? <Check className="size-4" /> : <ShoppingBag className="size-4" />}
                    {!p.orderable ? "Chỉ bán tại cửa hàng" : p.in_stock <= 0 ? "Hết hàng" : qty ? `Trong giỏ (${qty}) · thêm` : "Thêm vào giỏ"}
                  </button>
                </div>
              </article>
            );
          })}
        </div>
        {products && shown.length === 0 && (
          <div className="py-16 text-center text-[13.5px] text-slate-500">
            Không có sản phẩm phù hợp.{" "}
            <button onClick={() => { setQ(""); setCat("all"); }} className="font-medium text-blue-600 hover:underline">Xoá bộ lọc</button>
          </div>
        )}
      </div>

      <ProductDetail product={detail} inCart={detail ? inCart(detail.sku) : 0} onClose={() => setDetail(null)} onAdd={add} />
    </div>
  );
}

function ProductDetail({
  product: p,
  inCart,
  onClose,
  onAdd,
}: {
  product: ShopProduct | null;
  inCart: number;
  onClose: () => void;
  onAdd: (p: ShopProduct, qty: number) => void;
}) {
  const [qty, setQty] = useState(1);
  const [pic, setPic] = useState(0);
  useEffect(() => {
    setQty(1);
    setPic(0);
  }, [p?.sku]);
  useEffect(() => {
    if (!p) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [p, onClose]);
  if (!p || typeof document === "undefined") return null;
  const st = stockText(p);
  const max = Math.max(0, Math.min(20, p.in_stock - inCart));
  const buyable = p.orderable && max > 0;

  return createPortal(
    <div className="fixed inset-0 z-50 grid place-items-center overflow-y-auto p-4">
      <div className="absolute inset-0 bg-slate-900/30 animate-fade-up [animation-duration:120ms]" onClick={onClose} />
      <div role="dialog" aria-modal aria-label={p.name} className="relative my-auto w-full max-w-3xl overflow-hidden rounded-2xl border border-slate-200/80 bg-white shadow-xl animate-pop-in dark:border-white/10 dark:bg-[#111316]">
        <button onClick={onClose} className="absolute right-3 top-3 z-10 rounded-md p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-white/5" aria-label="Đóng">
          <X className="size-4" />
        </button>
        <div className="grid gap-6 p-6 md:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
          <div>
            <ProductArt category={p.category} brand={p.brand} sku={p.sku} name={p.name} image={p.images[pic] ?? p.images[0]} size="lg" />
            {p.images.length > 1 && (
              <div className="mt-2 flex gap-2 overflow-x-auto">
                {p.images.map((src, i) => (
                  <button
                    key={src}
                    onClick={() => setPic(i)}
                    aria-label={`Ảnh ${i + 1}`}
                    className={`size-14 shrink-0 overflow-hidden rounded-lg bg-white ring-1 transition dark:bg-white/5 ${i === pic ? "ring-2 ring-blue-500" : "ring-slate-200 hover:ring-slate-300 dark:ring-white/10"}`}
                  >
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={mediaUrl(src)} alt="" className="size-full object-contain p-1" />
                  </button>
                ))}
              </div>
            )}
            <ImageCreditLine credit={p.image_credits?.[p.images[pic] ?? p.images[0]]} />
            <div className="mt-4 space-y-2 text-[12.5px] text-slate-600 dark:text-slate-300">
              <div className="flex items-center gap-2"><ShieldCheck className="size-4 text-blue-600" /> Bảo hành chính hãng {p.warranty_months ?? 12} tháng</div>
              <div className="flex items-center gap-2"><Truck className="size-4 text-blue-600" /> Giao nhanh 2–4 giờ nội thành nếu kho gần còn hàng</div>
            </div>
          </div>
          <div className="min-w-0">
            <div className="text-[12px] font-medium uppercase tracking-wide text-slate-400">{p.brand} · {catOf(p.category).label}</div>
            <h2 className="mt-1 pr-8 text-[22px] font-semibold leading-tight tracking-[-0.01em] text-slate-900 dark:text-slate-100">{p.name}</h2>
            <div className="mt-3 flex items-baseline gap-3">
              <span className="text-[24px] font-semibold tabular-nums text-slate-900 dark:text-slate-100">{vnd(p.price)}</span>
              <span className={`text-[12.5px] font-medium ${st.tone}`}>{st.text}</span>
            </div>
            {p.description && <p className="mt-3 text-[13.5px] leading-relaxed text-slate-600 dark:text-slate-300">{p.description}</p>}

            {Object.keys(p.specs).length > 0 && (
              <dl className="mt-4 divide-y divide-slate-100 rounded-lg border border-slate-200/80 text-[13px] dark:divide-white/5 dark:border-white/10">
                {Object.entries(p.specs).map(([k, v]) => (
                  <div key={k} className="grid grid-cols-[120px_minmax(0,1fr)] gap-3 px-3 py-2">
                    <dt className="text-slate-500">{specLabel(k)}</dt>
                    <dd className="text-slate-800 dark:text-slate-100">{YES.test(v.trim()) ? "Có" : NO.test(v.trim()) ? "Không" : v}</dd>
                  </div>
                ))}
              </dl>
            )}

            {p.orderable && (
              <div className="mt-4 flex flex-wrap gap-1.5 text-[11.5px]">
                {Object.entries(p.stock).map(([city, n]) => (
                  <span key={city} className={`rounded-md px-2 py-0.5 ring-1 ${n > 0 ? "bg-emerald-50 text-emerald-700 ring-emerald-200/70 dark:bg-emerald-500/10 dark:text-emerald-300 dark:ring-emerald-500/20" : "bg-slate-50 text-slate-400 ring-slate-200/70 dark:bg-white/5 dark:ring-white/10"}`}>
                    {city}: {n > 0 ? `còn ${n}` : "hết"}
                  </span>
                ))}
              </div>
            )}

            <div className="mt-5 flex items-center gap-3">
              {buyable && <QtyStepper value={qty} onChange={(n) => setQty(Math.max(1, Math.min(max, n)))} max={max} />}
              <button
                onClick={() => {
                  onAdd(p, qty);
                  onClose();
                }}
                disabled={!buyable}
                className="inline-flex h-9 flex-1 items-center justify-center gap-1.5 rounded-lg bg-blue-600 px-4 text-[13.5px] font-medium text-white transition hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400 dark:disabled:bg-white/5"
              >
                <ShoppingBag className="size-4" />
                {!p.orderable ? "Chỉ bán tại cửa hàng" : max <= 0 ? (inCart ? "Đã lấy hết số hàng còn" : "Hết hàng") : "Thêm vào giỏ"}
              </button>
              {inCart > 0 && (
                <button onClick={() => { onClose(); openCart(); }} className="h-9 shrink-0 rounded-lg border border-slate-200 px-3 text-[13px] font-medium text-slate-700 hover:bg-slate-50 dark:border-white/10 dark:text-slate-200">
                  Xem giỏ ({inCart})
                </button>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}

// Nguồn ảnh: tác giả + giấy phép (Wikimedia Commons, bắt buộc với CC BY / BY-SA) hoặc hãng sản xuất + trang gốc
function ImageCreditLine({ credit }: { credit?: ImageCredit }) {
  if (!credit) return null;
  return (
    <p className="mt-1.5 truncate text-[11px] text-slate-400" title={`${credit.title} · ${credit.author} · ${credit.license}`}>
      Ảnh:{" "}
      <a href={credit.source} target="_blank" rel="noopener noreferrer" className="hover:text-slate-600 hover:underline dark:hover:text-slate-200">
        {credit.author}
      </a>{" "}
      ·{" "}
      {credit.license_url ? (
        <a href={credit.license_url} target="_blank" rel="noopener noreferrer license" className="hover:text-slate-600 hover:underline dark:hover:text-slate-200">
          {credit.license}
        </a>
      ) : (
        credit.license
      )}
      {credit.source.includes("wikimedia.org") && ", Wikimedia Commons"}
    </p>
  );
}
