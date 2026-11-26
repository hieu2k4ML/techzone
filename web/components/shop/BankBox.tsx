"use client";

import { useState } from "react";
import { Check, Copy, Landmark } from "lucide-react";
import { vnd } from "@/lib/api";
import type { Order } from "@/lib/types";

// Hướng dẫn chuyển khoản cho đơn đang chờ thanh toán (trang thanh toán thành công + trang Tài khoản)
export function BankBox({ bank }: { bank: NonNullable<Order["bank"]> }) {
  return (
    <div className="mt-6 rounded-xl border border-amber-200/80 bg-amber-50/60 p-4 dark:border-amber-500/20 dark:bg-amber-500/10">
      <div className="flex items-center gap-2 text-[13.5px] font-semibold text-amber-900 dark:text-amber-200">
        <Landmark className="size-4" /> Chuyển khoản để cửa hàng giao hàng
      </div>
      <dl className="mt-3 grid gap-2 text-[13px] sm:grid-cols-2">
        <CopyRow label="Ngân hàng" value={bank.bank} />
        <CopyRow label="Số tài khoản" value={bank.account_no} copy />
        <CopyRow label="Chủ tài khoản" value={bank.account_name} />
        <CopyRow label="Số tiền" value={vnd(bank.amount)} copy={String(bank.amount)} />
        <CopyRow label="Nội dung chuyển khoản" value={bank.content} copy className="sm:col-span-2" />
      </dl>
      <p className="mt-3 text-[12px] text-amber-800/80 dark:text-amber-200/70">
        Ghi đúng nội dung để cửa hàng đối soát. Đơn được giao sau khi nhân viên xác nhận đã nhận tiền.
      </p>
    </div>
  );
}

function CopyRow({ label, value, copy, className = "" }: { label: string; value: string; copy?: boolean | string; className?: string }) {
  const [done, setDone] = useState(false);
  const text = typeof copy === "string" ? copy : value;
  return (
    <div className={`rounded-lg bg-white/80 px-3 py-2 dark:bg-black/20 ${className}`}>
      <dt className="text-[11.5px] text-slate-500">{label}</dt>
      <dd className="flex items-center gap-2 font-medium text-slate-900 dark:text-slate-100">
        <span className="min-w-0 flex-1 break-all font-mono text-[13px]">{value}</span>
        {copy && (
          <button
            onClick={() => {
              navigator.clipboard?.writeText(text).then(() => {
                setDone(true);
                setTimeout(() => setDone(false), 1500);
              });
            }}
            className="shrink-0 rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-white/10"
            aria-label={`Sao chép ${label}`}
          >
            {done ? <Check className="size-3.5 text-emerald-600" /> : <Copy className="size-3.5" />}
          </button>
        )}
      </dd>
    </div>
  );
}
