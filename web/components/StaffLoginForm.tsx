"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { AuthCard, FooterLink, FormError, useForm } from "@/components/AuthCard";
import { UserIcon } from "@/components/icons";
import { api, ApiError, session } from "@/lib/api";

// Đăng nhập dashboard: cổng nhân viên (/staff/login) hoặc cổng quản trị (/admin/login, chỉ tài khoản admin)

function Form({ portal }: { portal: "staff" | "admin" }) {
  const router = useRouter();
  const params = useSearchParams();
  const next = params.get("next") || "/workspace";
  const { form, bind } = useForm({ username: "", password: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [shake, setShake] = useState(false);
  const admin = portal === "admin";

  useEffect(() => {
    const s = session.staff();
    if (session.token() && (!admin || s?.role === "admin")) router.replace(next);
  }, [admin, next, router]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      session.save(await api.login(form.username.trim(), form.password, portal));
      router.replace(next.startsWith("/") ? next : "/workspace");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Đăng nhập thất bại");
      setShake(true);
      setTimeout(() => setShake(false), 500);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthCard
      tone={admin ? "admin" : "staff"}
      badge={admin ? "Quản trị viên" : "Nhân viên"}
      title="Đăng nhập"
      highlight={admin ? "quản trị" : "nhân viên"}
      subtitle={admin ? "Quản lý tài khoản, duyệt nhân viên, thống kê" : "Dashboard chăm sóc khách hàng TechZone"}
      icon={<UserIcon className="size-7" />}
      footer={
        admin ? (
          <>
            <FooterLink text="Có mã mời quản trị?" href="/admin/register" label="Đăng ký quản trị" />
            <FooterLink text="Bạn là nhân viên?" href="/staff/login" label="Đăng nhập nhân viên" />
          </>
        ) : (
          <>
            <FooterLink text="Nhân viên mới?" href="/staff/register" label="Đăng ký tài khoản" />
            <FooterLink text="Quản trị viên?" href="/admin/login" label="Cổng quản trị" />
            <FooterLink text="Bạn là khách hàng?" href="/account/login" label="Đăng nhập khách hàng" />
          </>
        )
      }
    >
      <form onSubmit={submit} className={shake ? "[animation:shake_0.45s_ease]" : ""}>
        <label className="mb-1.5 block text-[12.5px] font-medium" htmlFor="u">
          Tên đăng nhập
        </label>
        <input id="u" {...bind("username")} autoComplete="username" autoFocus required className="field" />
        <label className="mt-4 mb-1.5 block text-[12.5px] font-medium" htmlFor="p">
          Mật khẩu
        </label>
        <input id="p" type="password" {...bind("password")} autoComplete="current-password" required className="field" />
        <FormError error={error} />
        <button type="submit" disabled={busy || !form.username || !form.password} className="btn-primary mt-5 w-full">
          {busy ? "Đang đăng nhập..." : "Đăng nhập"}
        </button>
      </form>
    </AuthCard>
  );
}

export function StaffLoginForm({ portal }: { portal: "staff" | "admin" }) {
  return (
    <Suspense>
      <Form portal={portal} />
    </Suspense>
  );
}
