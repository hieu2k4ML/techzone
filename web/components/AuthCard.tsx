"use client";

import Link from "next/link";
import { useState } from "react";

// Khung chung cho các trang đăng nhập / đăng ký (khách hàng, nhân viên, quản trị)

// Mỗi cổng một chấm nhận diện nhỏ (không tô màu cả khung)
const TONES = {
  customer: "bg-[var(--active)]",
  staff: "bg-emerald-500",
  admin: "bg-amber-500",
} as const;

export type AuthTone = keyof typeof TONES;

export function AuthCard({
  tone,
  badge,
  title,
  highlight,
  subtitle,
  children,
  footer,
}: {
  tone: AuthTone;
  badge: string;
  title: string;
  highlight: string;
  subtitle: string;
  icon?: React.ReactNode;
  children: React.ReactNode;
  footer?: React.ReactNode;
}) {
  return (
    <div className="grid min-h-[calc(100dvh-8rem)] place-items-center py-6">
      <div className="w-full max-w-[380px] animate-fade-up">
        <div className="mb-5">
          <div className="flex items-center gap-2 text-[12px] font-medium text-muted">
            <span className={`size-1.5 rounded-full ${TONES[tone]}`} />
            {badge}
          </div>
          <h1 className="mt-2 text-[22px] font-semibold tracking-[-0.01em]">
            {title} <span className="hl">{highlight}</span>
          </h1>
          <p className="mt-1 text-[13px] text-muted">{subtitle}</p>
        </div>
        <div className="card p-5">{children}</div>
        {footer && <div className="mt-4 space-y-1 text-[13px] text-muted">{footer}</div>}
      </div>
    </div>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1.5 block text-[12.5px] font-medium">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-xs text-muted">{hint}</span>}
    </label>
  );
}

export function FormError({ error }: { error: string | null }) {
  if (!error) return null;
  return <div className="mt-4 flex items-start gap-2 text-[13px] text-[var(--ink)] animate-pop-in"><span className="mt-[6px] size-1.5 shrink-0 rounded-full bg-red-500" />{error}</div>;
}

export function FooterLink({ text, href, label }: { text: string; href: string; label: string }) {
  return (
    <p>
      {text}{" "}
      <Link href={href} className="font-medium text-active hover:underline">
        {label}
      </Link>
    </p>
  );
}

export function DoneCard({ title, children, href, cta }: { title: string; children: React.ReactNode; href: string; cta: string }) {
  return (
    <div className="grid min-h-[calc(100dvh-8rem)] place-items-center">
      <div className="w-full max-w-[380px] animate-fade-up">
        <div className="flex items-center gap-2 text-[12px] font-medium text-muted">
          <span className="size-1.5 rounded-full bg-emerald-500" /> Hoàn tất
        </div>
        <h1 className="mt-2 text-[22px] font-semibold tracking-[-0.01em]">{title}</h1>
        <div className="mt-2 text-[13px] leading-relaxed text-muted">{children}</div>
        <Link href={href} className="btn-primary mt-6 w-full">
          {cta}
        </Link>
      </div>
    </div>
  );
}

/** Lỗi 422 của FastAPI là JSON khó đọc: đổi thành câu dễ hiểu. */
export function friendlyError(status: number, message: string, invalid: string) {
  return status === 422 ? invalid : message;
}

export function useForm<T extends Record<string, string>>(initial: T) {
  const [form, setForm] = useState(initial);
  const bind = (k: keyof T) => ({
    value: form[k],
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => setForm({ ...form, [k]: e.target.value }),
  });
  return { form, setForm, bind };
}
