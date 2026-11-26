"use client";

import { useSyncExternalStore } from "react";
import type { ShopProduct } from "./types";

// Giỏ hàng lưu trong trình duyệt (localStorage), đồng bộ giữa các tab. Giá ở đây chỉ để hiển thị:
// khi đặt hàng server tính lại giá, phí ship và kiểm tra tồn kho.

export type CartLine = { sku: string; qty: number; name: string; price: number; category: string; image?: string | null };

const KEY = "techzone_cart";
const EVENT = "techzone-cart";
export const MAX_QTY = 20;
const EMPTY: CartLine[] = [];

let cache: { raw: string | null; lines: CartLine[] } = { raw: null, lines: EMPTY };

function read(): CartLine[] {
  let raw: string | null = null;
  try {
    raw = localStorage.getItem(KEY);
  } catch {
    return cache.lines;
  }
  if (raw === cache.raw) return cache.lines;
  let lines: CartLine[] = EMPTY;
  try {
    const parsed = raw ? JSON.parse(raw) : [];
    if (Array.isArray(parsed)) lines = parsed.filter((l) => l && typeof l.sku === "string" && l.qty > 0);
  } catch {}
  cache = { raw, lines };
  return lines;
}

function write(lines: CartLine[]) {
  const raw = JSON.stringify(lines);
  cache = { raw, lines };
  try {
    localStorage.setItem(KEY, raw);
  } catch {}
  window.dispatchEvent(new Event(EVENT));
}

function subscribe(cb: () => void) {
  const onStorage = (e: StorageEvent) => e.key === KEY && cb();
  window.addEventListener(EVENT, cb);
  window.addEventListener("storage", onStorage);
  return () => {
    window.removeEventListener(EVENT, cb);
    window.removeEventListener("storage", onStorage);
  };
}

export function useCart() {
  const lines = useSyncExternalStore(subscribe, read, () => EMPTY);
  const count = lines.reduce((s, l) => s + l.qty, 0);
  const subtotal = lines.reduce((s, l) => s + l.qty * l.price, 0);
  return { lines, count, subtotal };
}

export const cart = {
  add(p: Pick<ShopProduct, "sku" | "name" | "price" | "category" | "images">, qty = 1) {
    const lines = read();
    const cur = lines.find((l) => l.sku === p.sku);
    const image = p.images[0] ?? null;
    write(
      cur
        ? lines.map((l) => (l.sku === p.sku ? { ...l, qty: Math.min(MAX_QTY, l.qty + qty), price: p.price, name: p.name, image } : l))
        : [...lines, { sku: p.sku, qty: Math.min(MAX_QTY, qty), name: p.name, price: p.price, category: p.category, image }],
    );
  },
  setQty(sku: string, qty: number) {
    write(qty <= 0 ? read().filter((l) => l.sku !== sku) : read().map((l) => (l.sku === sku ? { ...l, qty: Math.min(MAX_QTY, qty) } : l)));
  },
  remove(sku: string) {
    write(read().filter((l) => l.sku !== sku));
  },
  // Cập nhật giá / tên theo danh mục mới nhất, bỏ sản phẩm đã ngừng bán
  sync(products: ShopProduct[]) {
    const by = new Map(products.map((p) => [p.sku, p]));
    const lines = read();
    const next = lines.filter((l) => by.get(l.sku)?.orderable).map((l) => ({ ...l, name: by.get(l.sku)!.name, price: by.get(l.sku)!.price, image: by.get(l.sku)!.images[0] ?? null }));
    if (JSON.stringify(next) !== JSON.stringify(lines)) write(next);
  },
  clear() {
    write([]);
  },
};
