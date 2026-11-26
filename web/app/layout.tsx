import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import { Nav } from "@/components/Nav";
import { CartDrawer } from "@/components/shop/ShopUI";
import { ToastProvider } from "@/components/ui";
import "./globals.css";

// Inter cho giao diện; JetBrains Mono (tabular-nums) cho mã phiếu, thời gian, độ trễ, token, confidence
const body = Inter({
  subsets: ["latin", "vietnamese"],
  display: "swap",
  variable: "--font-body",
});
const code = JetBrains_Mono({
  subsets: ["latin", "vietnamese"],
  weight: ["400", "500", "600"],
  display: "swap",
  variable: "--font-code",
});

export const metadata: Metadata = {
  title: "TechZone Support",
  description: "Hệ thống chăm sóc khách hàng nhiều agent",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="vi" className={`${body.variable} ${code.variable}`}>
      <body className="font-sans text-sm">
        <ToastProvider>
          <Nav />
          <main className="mx-auto max-w-[1440px] px-4 py-6 sm:px-6">{children}</main>
          <CartDrawer />
        </ToastProvider>
      </body>
    </html>
  );
}
