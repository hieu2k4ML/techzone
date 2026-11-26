"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { CartButton } from "@/components/shop/ShopUI";

const links = [
  { href: "/shop", label: "Cửa hàng" },
  { href: "/chat", label: "Web chat" },
  { href: "/account", label: "Tài khoản" },
  { href: "/workspace", label: "Workspace" },
  { href: "/admin", label: "Dashboard" },
];

// Thanh trên cùng gọn: logo, mục điều hướng; mục đang mở có gạch chân xanh active.
export function Nav() {
  const pathname = usePathname();
  return (
    <header className="sticky top-0 z-40 border-b border-rule bg-[var(--paper)]">
      <div className="mx-auto flex h-12 max-w-[1440px] items-stretch gap-6 px-4 sm:px-6">
        <Link href="/chat" className="flex items-center gap-2">
          <span className="grid size-6 place-items-center rounded-[5px] fill-ink text-[10px] font-semibold">TZ</span>
          <span className="text-[13px] font-semibold">TechZone</span>
          <span className="hidden text-[13px] text-muted sm:inline">Support</span>
        </Link>
        <nav className="ml-auto flex gap-1 text-[13px]">
          {links.map((l) => {
            const active = pathname.startsWith(l.href);
            return (
              <Link
                key={l.href}
                href={l.href}
                aria-current={active ? "page" : undefined}
                className={`relative flex items-center whitespace-nowrap px-2.5 font-medium transition-colors ${
                  active ? "text-[var(--ink)]" : "text-muted hover:text-[var(--ink)]"
                }`}
              >
                {l.label}
                {active && <span aria-hidden className="absolute inset-x-2.5 -bottom-px h-[2px] bg-[var(--active)]" />}
              </Link>
            );
          })}
          <CartButton />
        </nav>
      </div>
    </header>
  );
}
