"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/Badge";
import { CloseIcon, PlusIcon } from "@/components/icons";
import { Modal, useToast } from "@/components/ui";
import { api, ApiError, fmtTime, vnd } from "@/lib/api";
import type { ProductCategory, ProductFull, ProductInput, Staff } from "@/lib/types";

// Danh mục sản phẩm (PostgreSQL). Bot tra giá / tồn kho từ đây nên sửa là bot thấy ngay.
// Nhân viên: cập nhật tồn kho. Quản trị viên: thêm sản phẩm, sửa giá / thông tin, ngừng hoặc mở bán lại.

export const CATEGORY: Record<ProductCategory, string> = {
  phone: "Điện thoại", laptop: "Laptop", tablet: "Máy tính bảng", audio: "Âm thanh", watch: "Đồng hồ",
  accessory: "Phụ kiện", software: "Phần mềm", gift_card: "Thẻ quà tặng",
};
const CITIES = ["Hà Nội", "TP. Hồ Chí Minh", "Đà Nẵng"];
const total = (stock: Record<string, number>) => Object.values(stock).reduce((a, b) => a + b, 0);

export function ProductsPanel({ me }: { me: Staff }) {
  const toast = useToast();
  const isAdmin = me.role === "admin";
  const [list, setList] = useState<ProductFull[] | null>(null);
  const [q, setQ] = useState("");
  const [cat, setCat] = useState<ProductCategory | "">("");
  const [showInactive, setShowInactive] = useState(false);
  const [editing, setEditing] = useState<ProductFull | "new" | null>(null);
  const [stocking, setStocking] = useState<ProductFull | null>(null);

  const load = useCallback(() => {
    api.adminProducts().then(setList).catch((e: ApiError) => toast(e.message, "error"));
  }, [toast]);
  useEffect(load, [load]);

  const shown = useMemo(() => {
    const term = q.trim().toLowerCase();
    return (list ?? []).filter((p) =>
      (showInactive || p.active) && (!cat || p.category === cat) &&
      (!term || `${p.sku} ${p.name} ${p.brand}`.toLowerCase().includes(term)));
  }, [list, q, cat, showInactive]);
  const inactiveCount = (list ?? []).filter((p) => !p.active).length;

  const toggleActive = async (p: ProductFull) => {
    if (p.active && !confirm(`Ngừng bán ${p.name}? Bot sẽ không giới thiệu và không tạo đơn mới cho sản phẩm này.`)) return;
    try {
      await api.updateProduct(p.sku, { active: !p.active });
      toast(p.active ? `Đã ngừng bán ${p.name}` : `Đã mở bán lại ${p.name}`);
      load();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Cập nhật thất bại", "error");
    }
  };

  return (
    <div className="p-5">
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Tìm theo mã, tên, hãng..." className="field h-9 w-full sm:w-64" />
        <select value={cat} onChange={(e) => setCat(e.target.value as ProductCategory | "")} className="field h-9 w-auto">
          <option value="">Tất cả danh mục</option>
          {Object.entries(CATEGORY).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        {inactiveCount > 0 && (
          <label className="flex items-center gap-1.5 text-[13px] text-muted">
            <input type="checkbox" checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} />
            Hiện {inactiveCount} sản phẩm ngừng bán
          </label>
        )}
        <div className="flex-1" />
        {isAdmin && (
          <button onClick={() => setEditing("new")} className="btn-primary">
            <PlusIcon className="size-4" /> Thêm sản phẩm
          </button>
        )}
      </div>
      <p className="mb-3 text-[12px] text-muted">
        Bot tra giá, tồn kho và bảo hành từ danh mục này; thay đổi có hiệu lực ngay.
        {!isAdmin && " Nhân viên cập nhật được tồn kho; giá và thông tin sản phẩm do quản trị viên sửa."}
      </p>

      {list === null ? (
        <div className="space-y-3">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-12" />)}</div>
      ) : shown.length === 0 ? (
        <div className="py-12 text-center text-[13px] text-muted">Không có sản phẩm phù hợp.</div>
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="panel border-b border-rule text-left">
              {["Mã", "Sản phẩm", "Danh mục", "Giá", "Tồn kho", "Bảo hành", "Cập nhật", ""].map((h) => (
                <th key={h} className="whitespace-nowrap px-3 py-2 text-[12px] font-medium text-muted">{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((p, i) => {
              const n = total(p.stock);
              return (
                <tr key={p.sku} className={`row-hover border-b border-rule align-top last:border-0 ${p.active ? "" : "opacity-60"}`}
                    style={{ animationDelay: `${Math.min(i, 12) * 35}ms` }}>
                  <td className="whitespace-nowrap px-3 py-2.5 num text-xs font-semibold">{p.sku}</td>
                  <td className="px-3 py-2.5">
                    <div className="font-medium">{p.name}</div>
                    <div className="text-xs text-muted">{p.brand}{!p.active && " · ngừng bán"}</div>
                  </td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-muted">{CATEGORY[p.category] ?? p.category}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 font-medium tabular-nums">{vnd(p.price)}</td>
                  <td className="px-3 py-2.5">
                    <Badge tone={n === 0 ? "red" : n < 5 ? "amber" : "green"}>{n === 0 ? "Hết hàng" : `${n} máy`}</Badge>
                    <div className="mt-1 text-xs text-muted">
                      {Object.entries(p.stock).filter(([, v]) => v > 0).map(([c, v]) => `${c}: ${v}`).join(" · ")}
                    </div>
                  </td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-muted">{p.warranty_months ? `${p.warranty_months} tháng` : "—"}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-xs text-muted">
                    {p.updated_at ? fmtTime(p.updated_at) : "—"}
                    {p.updated_by && p.updated_by !== "seed" && <div>bởi {p.updated_by}</div>}
                  </td>
                  <td className="px-3 py-2.5">
                    <div className="flex flex-wrap justify-end gap-1.5">
                      <button onClick={() => setStocking(p)} className="btn-ghost h-7 px-2.5 text-[12px]">Tồn kho</button>
                      {isAdmin && <button onClick={() => setEditing(p)} className="btn-ghost h-7 px-2.5 text-[12px]">Sửa</button>}
                      {isAdmin && (
                        <button onClick={() => toggleActive(p)} className="btn-ghost h-7 px-2.5 text-[12px]">
                          {p.active ? "Ngừng bán" : "Mở bán"}
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}

      <StockModal product={stocking} onClose={() => setStocking(null)} onSaved={() => { setStocking(null); load(); }} />
      <ProductModal product={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); load(); }} />
    </div>
  );
}

// ---------------------------------------------------------------- tồn kho theo thành phố
function StockRows({ rows, onChange }: { rows: [string, number][]; onChange: (rows: [string, number][]) => void }) {
  return (
    <div className="space-y-2">
      {rows.map(([city, qty], i) => (
        <div key={i} className="flex gap-2">
          <input value={city} onChange={(e) => onChange(rows.map((r, j) => (j === i ? [e.target.value, r[1]] : r)))}
                 placeholder="Thành phố" maxLength={40} className="field min-w-0 flex-1" />
          <input type="number" min={0} max={1000000} value={qty}
                 onChange={(e) => onChange(rows.map((r, j) => (j === i ? [r[0], Math.max(0, Math.floor(Number(e.target.value) || 0))] : r)))}
                 className="field w-24 tabular-nums" aria-label={`Số lượng tại ${city || "thành phố"}`} />
          <button type="button" onClick={() => onChange(rows.filter((_, j) => j !== i))} className="rounded-lg px-2 text-muted hover:text-rose-600" aria-label="Bỏ">
            <CloseIcon className="size-4" />
          </button>
        </div>
      ))}
      <button type="button" onClick={() => onChange([...rows, ["", 0]])} className="text-xs font-semibold text-brand-600 hover:underline">+ Thêm thành phố</button>
    </div>
  );
}

const toStock = (rows: [string, number][]) =>
  Object.fromEntries(rows.map(([c, n]) => [c.trim(), n] as [string, number]).filter(([c]) => c));
const stockRows = (stock: Record<string, number>): [string, number][] => {
  const rows = Object.entries(stock);
  return rows.length ? rows : CITIES.map((c) => [c, 0]);
};

function StockModal({ product, onClose, onSaved }: { product: ProductFull | null; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [rows, setRows] = useState<[string, number][]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (product) setRows(stockRows(product.stock)); }, [product]);
  if (!product) return null;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api.updateProduct(product.sku, { stock: toStock(rows) });
      toast(`Đã cập nhật tồn kho ${product.name}`);
      onSaved();
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Cập nhật thất bại", "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open onClose={onClose} title={`Tồn kho · ${product.name}`}>
      <form onSubmit={submit} className="space-y-3">
        <StockRows rows={rows} onChange={setRows} />
        <div className="flex justify-end gap-2 pt-2">
          <button type="button" onClick={onClose} className="btn-ghost">Huỷ</button>
          <button type="submit" disabled={busy} className="btn-primary">{busy ? "Đang lưu..." : "Lưu"}</button>
        </div>
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------- thêm / sửa (quản trị viên)
const EMPTY: ProductInput = { sku: "", name: "", category: "phone", brand: "", price: 0, specs: {}, warranty_months: 12, stock: {}, description: "" };

function ProductModal({ product, onClose, onSaved }: { product: ProductFull | "new" | null; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const isNew = product === "new";
  const [f, setF] = useState<ProductInput>(EMPTY);
  const [specs, setSpecs] = useState("");
  const [rows, setRows] = useState<[string, number][]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!product) return;
    const p = product === "new" ? EMPTY : product;
    setF({ sku: p.sku, name: p.name, category: p.category, brand: p.brand, price: p.price, specs: p.specs,
           warranty_months: p.warranty_months, stock: p.stock, description: p.description });
    setSpecs(Object.entries(p.specs).map(([k, v]) => `${k}: ${v}`).join("\n"));
    setRows(stockRows(p.stock));
    setError(null);
  }, [product]);
  if (!product) return null;

  const set = <K extends keyof ProductInput>(k: K, v: ProductInput[K]) => setF((x) => ({ ...x, [k]: v }));

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    const parsed: Record<string, string> = {};
    for (const line of specs.split("\n").map((l) => l.trim()).filter(Boolean)) {
      const i = line.indexOf(":");
      if (i <= 0) return setError(`Thông số "${line}" cần dạng "tên: giá trị"`);
      parsed[line.slice(0, i).trim()] = line.slice(i + 1).trim();
    }
    const body = { ...f, sku: f.sku.trim().toUpperCase(), name: f.name.trim(), brand: f.brand.trim(), description: f.description.trim(),
                   specs: parsed, stock: toStock(rows) };
    setBusy(true);
    try {
      if (isNew) {
        await api.createProduct(body);
        toast(`Đã thêm ${body.name}`);
      } else {
        const { sku, ...changes } = body;
        await api.updateProduct(sku, changes);
        toast(`Đã lưu ${body.name}`);
      }
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? (err.status === 422 ? "Kiểm tra lại mã, tên (ít nhất 2 ký tự) và giá" : err.message) : "Lưu thất bại");
    } finally {
      setBusy(false);
    }
  };

  const label = "mb-1.5 block text-sm font-medium";
  return (
    <Modal open onClose={onClose} title={isNew ? "Thêm sản phẩm" : `Sửa ${product.sku}`}>
      <form onSubmit={submit} className="space-y-3">
        <div className="grid grid-cols-2 gap-3">
          <label className="block">
            <span className={label}>Mã SKU</span>
            <input value={f.sku} onChange={(e) => set("sku", e.target.value)} disabled={!isNew} required pattern="[A-Za-z0-9][A-Za-z0-9\-]{1,39}"
                   placeholder="PH-IP16-128" className="field num" autoFocus={isNew} />
          </label>
          <label className="block">
            <span className={label}>Danh mục</span>
            <select value={f.category} onChange={(e) => set("category", e.target.value as ProductCategory)} className="field">
              {Object.entries(CATEGORY).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
        </div>
        <label className="block">
          <span className={label}>Tên sản phẩm</span>
          <input value={f.name} onChange={(e) => set("name", e.target.value)} required minLength={2} maxLength={120} className="field" />
        </label>
        <div className="grid grid-cols-3 gap-3">
          <label className="block">
            <span className={label}>Hãng</span>
            <input value={f.brand} onChange={(e) => set("brand", e.target.value)} maxLength={60} className="field" />
          </label>
          <label className="block">
            <span className={label}>Giá (đ)</span>
            <input type="number" min={0} step={1000} value={f.price} onChange={(e) => set("price", Math.max(0, Number(e.target.value) || 0))}
                   required className="field tabular-nums" />
          </label>
          <label className="block">
            <span className={label}>Bảo hành (tháng)</span>
            <input type="number" min={0} max={120} value={f.warranty_months}
                   onChange={(e) => set("warranty_months", Math.max(0, Number(e.target.value) || 0))} className="field tabular-nums" />
          </label>
        </div>
        <label className="block">
          <span className={label}>Thông số <span className="font-normal text-muted">(mỗi dòng &quot;tên: giá trị&quot;)</span></span>
          <textarea value={specs} onChange={(e) => setSpecs(e.target.value)} rows={4} placeholder={"chip: A18\nram: 8GB"} className="field h-auto py-2 font-mono text-[12px]" />
        </label>
        <label className="block">
          <span className={label}>Mô tả</span>
          <textarea value={f.description} onChange={(e) => set("description", e.target.value)} rows={2} maxLength={2000} className="field h-auto py-2" />
        </label>
        <div>
          <span className={label}>Tồn kho</span>
          <StockRows rows={rows} onChange={setRows} />
        </div>
        {error && <div className="flex items-center gap-2 text-[13px] before:size-1.5 before:shrink-0 before:rounded-full before:bg-red-500 before:content-['']">{error}</div>}
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} className="btn-ghost">Huỷ</button>
          <button type="submit" disabled={busy} className="btn-primary">{busy ? "Đang lưu..." : isNew ? "Thêm" : "Lưu"}</button>
        </div>
      </form>
    </Modal>
  );
}
