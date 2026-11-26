"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowRight, Headphones, KeyRound, ShieldCheck, UserRound } from "lucide-react";
import { session } from "@/lib/api";
import type { Staff } from "@/lib/types";

// Cổng tài khoản: 3 khu đăng nhập / đăng ký tách biệt cho khách hàng, nhân viên, quản trị viên.

type Portal = {
  key: "customer" | "staff" | "admin";
  title: string;
  desc: string;
  icon: typeof UserRound;
  accent: string; // màu icon + viền khi di chuột
  login: string;
  register: string;
  registerNote: string;
  perks: string[];
};

const PORTALS: Portal[] = [
  {
    key: "customer",
    title: "Khách hàng",
    desc: "Theo dõi đơn hàng và chat với cửa hàng mà không cần nhập lại số điện thoại.",
    icon: UserRound,
    accent: "bg-blue-50 text-blue-600 ring-blue-100 group-hover:border-blue-300",
    login: "/account/login?next=/account",
    register: "/account/register",
    registerNote: "Đăng ký miễn phí bằng số điện thoại",
    perks: ["Tra đơn ngay trong khung chat", "Lịch sử đơn và hành trình giao hàng", "Hỗ trợ đổi trả, bảo hành"],
  },
  {
    key: "staff",
    title: "Nhân viên",
    desc: "Trả lời khách, tiếp quản hội thoại từ AI và xử lý phiếu hỗ trợ.",
    icon: Headphones,
    accent: "bg-emerald-50 text-emerald-600 ring-emerald-100 group-hover:border-emerald-300",
    login: "/staff/login?next=/workspace",
    register: "/staff/register",
    registerNote: "Tài khoản mới cần quản trị viên duyệt",
    perks: ["Workspace 3 cột theo dõi các AI agent", "Tiếp quản hội thoại khi khách cần người", "Duyệt hoàn tiền, cập nhật phiếu"],
  },
  {
    key: "admin",
    title: "Quản trị viên",
    desc: "Quản lý tài khoản nhân viên, duyệt đăng ký và xem thống kê vận hành.",
    icon: ShieldCheck,
    accent: "bg-amber-50 text-amber-600 ring-amber-100 group-hover:border-amber-300",
    login: "/admin/login?next=/admin",
    register: "/admin/register",
    registerNote: "Cần mã mời quản trị",
    perks: ["Duyệt / khoá tài khoản nhân viên", "Thống kê chất lượng bot và CSAT", "Quản lý đơn hàng, khách hàng"],
  },
];

export function AccountPortal() {
  const [staff, setStaff] = useState<Staff | null>(null);
  useEffect(() => setStaff(session.token() ? session.staff() : null), []);

  return (
    <div className="mx-auto max-w-6xl py-4">
      <div className="mx-auto max-w-2xl text-center">
        <span className="inline-flex items-center gap-1.5 rounded-full border border-blue-200 bg-blue-50 px-3 py-1 text-[12px] font-medium text-blue-700">
          <KeyRound className="size-3.5" /> Tài khoản TechZone
        </span>
        <h1 className="mt-4 text-[28px] font-semibold tracking-[-0.02em] text-slate-900 dark:text-slate-100">Bạn đăng nhập với vai trò nào?</h1>
        <p className="mt-2 text-[14px] text-slate-500">Mỗi vai trò có cổng đăng nhập và đăng ký riêng.</p>
      </div>

      <div className="mt-10 grid gap-5 md:grid-cols-3">
        {PORTALS.map((p) => {
          const signedIn = staff && (p.key === "staff" || (p.key === "admin" && staff.role === "admin")) ? staff : null;
          return (
            <section
              key={p.key}
              className="group flex flex-col rounded-2xl border border-slate-200/80 bg-white p-6 shadow-[0_1px_3px_rgba(0,0,0,0.04)] transition hover:shadow-md hover:shadow-slate-200/50 dark:border-white/10 dark:bg-[#111316] dark:hover:shadow-none"
            >
              <span className={`grid size-11 place-items-center rounded-xl ring-1 ${p.accent.split(" group-hover")[0]}`}>
                <p.icon className="size-5" />
              </span>
              <h2 className="mt-4 text-[17px] font-semibold text-slate-900 dark:text-slate-100">{p.title}</h2>
              <p className="mt-1 text-[13.5px] leading-relaxed text-slate-500">{p.desc}</p>
              <ul className="mt-4 space-y-1.5 border-t border-slate-100 pt-4 text-[13px] text-slate-600 dark:border-white/5 dark:text-slate-300">
                {p.perks.map((x) => (
                  <li key={x} className="flex gap-2">
                    <span className="mt-[7px] size-1 shrink-0 rounded-full bg-slate-400" />
                    {x}
                  </li>
                ))}
              </ul>

              <div className="mt-auto pt-6">
                {signedIn ? (
                  <>
                    <div className="mb-3 rounded-lg bg-slate-50 px-3 py-2 text-[12.5px] text-slate-600 dark:bg-white/5 dark:text-slate-300">
                      Đang đăng nhập: <b className="text-slate-900 dark:text-slate-100">{signedIn.name}</b>
                    </div>
                    <Link
                      href={p.key === "admin" ? "/admin" : "/workspace"}
                      className="inline-flex h-10 w-full items-center justify-center gap-1.5 rounded-lg bg-blue-600 text-[13.5px] font-medium text-white transition hover:bg-blue-700"
                    >
                      {p.key === "admin" ? "Mở trang quản trị" : "Mở Workspace"} <ArrowRight className="size-4" />
                    </Link>
                  </>
                ) : (
                  <>
                    <Link
                      href={p.login}
                      className="inline-flex h-10 w-full items-center justify-center gap-1.5 rounded-lg bg-blue-600 text-[13.5px] font-medium text-white transition hover:bg-blue-700"
                    >
                      Đăng nhập <ArrowRight className="size-4" />
                    </Link>
                    <Link
                      href={p.register}
                      className="mt-2 inline-flex h-10 w-full items-center justify-center rounded-lg border border-slate-200 bg-white text-[13.5px] font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 dark:border-white/10 dark:bg-transparent dark:text-slate-200"
                    >
                      Đăng ký
                    </Link>
                    <p className="mt-2 text-center text-[11.5px] text-slate-400">{p.registerNote}</p>
                  </>
                )}
              </div>
            </section>
          );
        })}
      </div>
    </div>
  );
}
