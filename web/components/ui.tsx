"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CloseIcon } from "./icons";

// ------------------------------------------------------------------ avatar chữ cái
// Ô vuông bo nhẹ, nền panel, chữ đậm: trung tính, không màu sặc sỡ
export function Avatar({ name, size = "size-8", className = "" }: { name: string; size?: string; className?: string }) {
  const words = name.trim().split(/\s+/);
  const initials = (words.length > 1 ? words[words.length - 2][0] + words[words.length - 1][0] : name.slice(0, 2)).toUpperCase();
  return (
    <div
      className={`grid shrink-0 place-items-center rounded-[5px] border border-rule bg-[var(--panel)] text-[11px] font-semibold text-[var(--ink)] ${size} ${className}`}
    >
      {initials}
    </div>
  );
}

// ------------------------------------------------------------------ số liệu
// Công cụ vận hành: số hiện ngay, không chạy đếm (giữ tên cũ để không phải sửa nơi gọi)
export function AnimatedNumber({ value }: { value: number; duration?: number }) {
  return <>{value.toLocaleString("vi-VN")}</>;
}

// ------------------------------------------------------------------ trạng thái "đang xử lý"
// Chấm hổ phách nhấp nháy + chữ: trạng thái Thinking
export function TypingDots({ label = "Đang xử lý" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 text-[13px] text-muted" aria-label={label}>
      <span className="relative flex size-1.5">
        <span className="absolute inline-flex size-full animate-ping rounded-full bg-amber-500 opacity-60" />
        <span className="relative inline-flex size-1.5 rounded-full bg-amber-500" />
      </span>
      {label}…
    </div>
  );
}

// ------------------------------------------------------------------ toast
type ToastKind = "success" | "error" | "info";
interface ToastItem {
  id: number;
  kind: ToastKind;
  text: string;
  leaving?: boolean;
}

const ToastCtx = createContext<(text: string, kind?: ToastKind) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const seq = useRef(0);

  const dismiss = useCallback((id: number) => {
    setItems((xs) => xs.map((x) => (x.id === id ? { ...x, leaving: true } : x)));
    setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== id)), 250);
  }, []);

  const push = useCallback(
    (text: string, kind: ToastKind = "success") => {
      const id = ++seq.current;
      setItems((xs) => [...xs.slice(-3), { id, kind, text }]);
      setTimeout(() => dismiss(id), 4000);
    },
    [dismiss],
  );

  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="pointer-events-none fixed bottom-4 right-4 z-[60] flex w-[min(360px,calc(100vw-2rem))] flex-col gap-2">
        {items.map((t) => (
          <div
            key={t.id}
            role="status"
            className={`card pointer-events-auto flex items-start gap-2.5 bg-[var(--panel)] px-3.5 py-2.5 text-[13px] transition duration-150 ${
              t.leaving ? "translate-x-2 opacity-0" : "animate-slide-in-right"
            }`}
          >
            <span className={`mt-[5px] size-1.5 shrink-0 rounded-full ${t.kind === "success" ? "bg-emerald-500" : t.kind === "error" ? "bg-red-500" : "bg-[var(--active)]"}`} />
            <span className="flex-1">{t.text}</span>
            <button onClick={() => dismiss(t.id)} className="text-muted hover:text-[var(--ink)]" aria-label="Đóng">
              <CloseIcon className="size-3.5" />
            </button>
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

// ------------------------------------------------------------------ modal
export function Modal({
  open,
  onClose,
  title,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: React.ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open || typeof document === "undefined") return null;
  // Portal ra body: modal không bị khung cha có transform/overflow (thẻ bảng có animation) giam lại hoặc cắt mất
  return createPortal(
    <div className="fixed inset-0 z-50 grid place-items-center overflow-y-auto p-4">
      <div className="absolute inset-0 bg-black/30 animate-fade-up [animation-duration:120ms]" onClick={onClose} />
      <div role="dialog" aria-modal aria-label={title} className="card relative my-auto w-full max-w-md p-5 animate-pop-in">
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-[15px] font-semibold">{title}</h2>
          <button onClick={onClose} className="rounded p-1 text-muted transition hover:bg-[var(--hover)] hover:text-[var(--ink)]" aria-label="Đóng">
            <CloseIcon />
          </button>
        </div>
        {children}
      </div>
    </div>,
    document.body,
  );
}
