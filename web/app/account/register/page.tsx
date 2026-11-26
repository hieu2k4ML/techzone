"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { AuthCard, Field, FooterLink, FormError, friendlyError, useForm } from "@/components/AuthCard";
import { UserIcon } from "@/components/icons";
import { api, ApiError, customerSession } from "@/lib/api";

// Khách hàng tự đăng ký: dùng được ngay (không cần duyệt). SĐT dùng để tra đơn và liên kết Telegram.

export default function CustomerRegisterPage() {
  const router = useRouter();
  const { form, bind } = useForm({ name: "", phone: "", email: "", password: "", confirm: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (form.password !== form.confirm) return setError("Mật khẩu nhập lại không khớp");
    setBusy(true);
    try {
      customerSession.save(
        await api.customerRegister({
          name: form.name.trim(),
          phone: form.phone.replace(/[\s.-]/g, ""),
          email: form.email.trim() || null,
          password: form.password,
        }),
      );
      // ?next=/checkout (đăng ký từ giỏ hàng): quay lại đúng trang; chỉ nhận đường dẫn nội bộ
      const next = new URLSearchParams(window.location.search).get("next") || "";
      router.replace(next.startsWith("/") && !next.startsWith("//") ? next : "/account");
    } catch (err) {
      setError(err instanceof ApiError ? friendlyError(err.status, err.message, "Kiểm tra lại số điện thoại (10 số), email và mật khẩu (tối thiểu 8 ký tự)") : "Đăng ký thất bại");
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthCard
      tone="customer"
      badge="Khách hàng"
      title="Tạo tài khoản"
      highlight="TechZone"
      subtitle="Theo dõi đơn hàng và chat với cửa hàng ở mọi thiết bị"
      icon={<UserIcon className="size-7" />}
      footer={
        <>
          <FooterLink text="Đã có tài khoản?" href="/account/login" label="Đăng nhập" />
          <FooterLink text="Nhân viên cửa hàng?" href="/staff/login" label="Đăng nhập nhân viên" />
        </>
      }
    >
      <form onSubmit={submit} className="space-y-4">
        <Field label="Họ tên">
          <input {...bind("name")} required maxLength={80} autoFocus autoComplete="name" className="field" />
        </Field>
        <Field label="Số điện thoại" hint="Dùng để tra đơn hàng và liên kết khi chat qua Telegram">
          <input {...bind("phone")} required inputMode="tel" autoComplete="tel" placeholder="0912345678" className="field" />
        </Field>
        <Field label="Email (không bắt buộc)">
          <input type="email" {...bind("email")} autoComplete="email" className="field" />
        </Field>
        <Field label="Mật khẩu" hint="Tối thiểu 8 ký tự">
          <input type="password" {...bind("password")} required minLength={8} autoComplete="new-password" className="field" />
        </Field>
        <Field label="Nhập lại mật khẩu">
          <input type="password" {...bind("confirm")} required minLength={8} autoComplete="new-password" className="field" />
        </Field>
        <FormError error={error} />
        <button type="submit" disabled={busy} className="btn-primary w-full">
          {busy ? "Đang tạo..." : "Tạo tài khoản"}
        </button>
      </form>
    </AuthCard>
  );
}
