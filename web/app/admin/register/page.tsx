"use client";

import { useState } from "react";
import { AuthCard, DoneCard, Field, FooterLink, FormError, friendlyError, useForm } from "@/components/AuthCard";
import { UserIcon } from "@/components/icons";
import { api, ApiError } from "@/lib/api";

// Đăng ký tài khoản quản trị: cần MÃ MỜI (ADMIN_INVITE_CODE trong .env của server). Không có mã thì không tự tạo được admin.

export default function AdminRegisterPage() {
  const { form, bind } = useForm({ name: "", username: "", password: "", confirm: "", invite_code: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (form.password !== form.confirm) return setError("Mật khẩu nhập lại không khớp");
    setBusy(true);
    try {
      await api.adminRegister({
        name: form.name.trim(),
        username: form.username.trim().toLowerCase(),
        password: form.password,
        invite_code: form.invite_code.trim(),
      });
      setDone(true);
    } catch (err) {
      setError(err instanceof ApiError ? friendlyError(err.status, err.message, "Tên đăng nhập 3-32 ký tự (chữ thường, số, . _ -), mật khẩu tối thiểu 8 ký tự") : "Đăng ký thất bại");
    } finally {
      setBusy(false);
    }
  };

  if (done)
    return (
      <DoneCard title="Đã tạo tài khoản quản trị" href="/admin/login" cta="Đăng nhập quản trị">
        Tài khoản <b>@{form.username.trim().toLowerCase()}</b> đã có quyền quản trị và dùng được ngay.
      </DoneCard>
    );

  return (
    <AuthCard
      tone="admin"
      badge="Quản trị viên"
      title="Đăng ký"
      highlight="quản trị"
      subtitle="Cần mã mời do quản trị viên hiện tại cung cấp"
      icon={<UserIcon className="size-7" />}
      footer={<FooterLink text="Đã có tài khoản?" href="/admin/login" label="Đăng nhập quản trị" />}
    >
      <form onSubmit={submit} className="space-y-4">
        <Field label="Mã mời">
          <input {...bind("invite_code")} required autoFocus className="field num" autoComplete="off" />
        </Field>
        <Field label="Họ tên">
          <input {...bind("name")} required maxLength={80} autoComplete="name" className="field" />
        </Field>
        <Field label="Tên đăng nhập" hint="Chữ thường, số, dấu . _ - (3-32 ký tự)">
          <input {...bind("username")} required pattern="[a-zA-Z0-9_.\-]{3,32}" autoComplete="username" className="field" />
        </Field>
        <Field label="Mật khẩu" hint="Tối thiểu 8 ký tự">
          <input type="password" {...bind("password")} required minLength={8} autoComplete="new-password" className="field" />
        </Field>
        <Field label="Nhập lại mật khẩu">
          <input type="password" {...bind("confirm")} required minLength={8} autoComplete="new-password" className="field" />
        </Field>
        <FormError error={error} />
        <button type="submit" disabled={busy} className="btn-primary w-full">
          {busy ? "Đang tạo..." : "Tạo tài khoản quản trị"}
        </button>
      </form>
    </AuthCard>
  );
}
