"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { AuthCard, Field, FooterLink, FormError, useForm } from "@/components/AuthCard";
import { UserIcon } from "@/components/icons";
import { api, ApiError, customerSession } from "@/lib/api";

function Form() {
  const router = useRouter();
  const raw = useSearchParams().get("next") || "";
  const next = raw.startsWith("/") && !raw.startsWith("//") ? raw : "/account"; // chỉ đường dẫn nội bộ
  const { form, bind } = useForm({ login: "", password: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (customerSession.token()) router.replace(next);
  }, [next, router]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      customerSession.save(await api.customerLogin(form.login.trim(), form.password));
      router.replace(next);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Đăng nhập thất bại");
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthCard
      tone="customer"
      badge="Khách hàng"
      title="Đăng nhập"
      highlight="TechZone"
      subtitle="Xem đơn hàng và chat với cửa hàng"
      icon={<UserIcon className="size-7" />}
      footer={
        <>
          <FooterLink text="Chưa có tài khoản?" href="/account/register" label="Đăng ký" />
          <FooterLink text="Nhân viên cửa hàng?" href="/staff/login" label="Đăng nhập nhân viên" />
        </>
      }
    >
      <form onSubmit={submit} className="space-y-4">
        <Field label="Số điện thoại hoặc email">
          <input {...bind("login")} required autoFocus autoComplete="username" className="field" />
        </Field>
        <Field label="Mật khẩu">
          <input type="password" {...bind("password")} required autoComplete="current-password" className="field" />
        </Field>
        <FormError error={error} />
        <button type="submit" disabled={busy || !form.login || !form.password} className="btn-primary w-full">
          {busy ? "Đang đăng nhập..." : "Đăng nhập"}
        </button>
      </form>
    </AuthCard>
  );
}

export default function CustomerLoginPage() {
  return (
    <Suspense>
      <Form />
    </Suspense>
  );
}
