"use client";

import { useState } from "react";
import { AuthCard, DoneCard, Field, FooterLink, FormError } from "@/components/AuthCard";
import { UserIcon } from "@/components/icons";
import { api, ApiError } from "@/lib/api";

export default function RegisterPage() {
  const [form, setForm] = useState({ name: "", username: "", password: "", confirm: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (form.password !== form.confirm) {
      setError("Mật khẩu nhập lại không khớp");
      return;
    }
    setBusy(true);
    try {
      await api.register({ name: form.name.trim(), username: form.username.trim().toLowerCase(), password: form.password });
      setDone(true);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.status === 422
            ? "Tên đăng nhập 3-32 ký tự (chữ thường, số, . _ -), mật khẩu tối thiểu 8 ký tự"
            : err.message
          : "Đăng ký thất bại",
      );
    } finally {
      setBusy(false);
    }
  };

  if (done) {
    return (
      <DoneCard title="Đã gửi đăng ký" href="/staff/login" cta="Về trang đăng nhập">
        Tài khoản <b className="text-[var(--ink)]">@{form.username.trim().toLowerCase()}</b> đang chờ quản trị viên duyệt. Sau khi được
        duyệt, bạn đăng nhập bằng tên và mật khẩu vừa tạo.
      </DoneCard>
    );
  }

  return (
    <AuthCard
      tone="staff"
      badge="Cổng nhân viên"
      title="Đăng ký"
      highlight="nhân viên"
      subtitle="Tài khoản cần quản trị viên duyệt trước khi dùng."
      icon={<UserIcon />}
      footer={<FooterLink text="Đã có tài khoản?" href="/staff/login" label="Đăng nhập" />}
    >
      <form onSubmit={submit}>
        <div className="space-y-4">
          <Field label="Họ tên">
            <input value={form.name} onChange={set("name")} required maxLength={80} autoFocus autoComplete="name" className="field" />
          </Field>
          <Field label="Tên đăng nhập" hint="Chữ thường, số, dấu . _ - (3-32 ký tự)">
            <input value={form.username} onChange={set("username")} required pattern="[a-zA-Z0-9_.\-]{3,32}" autoComplete="username" className="field" />
          </Field>
          <Field label="Mật khẩu" hint="Tối thiểu 8 ký tự">
            <input type="password" value={form.password} onChange={set("password")} required minLength={8} autoComplete="new-password" className="field" />
          </Field>
          <Field label="Nhập lại mật khẩu">
            <input type="password" value={form.confirm} onChange={set("confirm")} required minLength={8} autoComplete="new-password" className="field" />
          </Field>
        </div>
        <FormError error={error} />
        <button type="submit" disabled={busy} className="btn-primary mt-5 w-full">
          {busy ? "Đang gửi..." : "Gửi đăng ký"}
        </button>
      </form>
    </AuthCard>
  );
}
