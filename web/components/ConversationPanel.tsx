"use client";

import { useEffect, useRef, useState } from "react";
import { CloseIcon, SendIcon, TelegramIcon } from "@/components/icons";
import { Avatar, useToast } from "@/components/ui";
import { api, ApiError, fmtClock } from "@/lib/api";
import type { Conversation, Message, TurnTrace } from "@/lib/types";

// Khung hội thoại cho nhân viên: luồng phẳng, phân tách bằng đường kẻ 1px.
// Dưới mỗi câu bot trả lời có dòng vết xử lý (agent, confidence, độ trễ, token) bằng font mono — không đóng thành thẻ.

const ROLE_LABEL = { user: "Khách", assistant: "Bot", staff: "Nhân viên" } as const;

export function ConversationPanel({
  userId,
  onClose,
  onReplied,
}: {
  userId: string;
  onClose: () => void;
  onReplied: () => void;
}) {
  const toast = useToast();
  const [conv, setConv] = useState<Conversation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [showTrace, setShowTrace] = useState(true);
  const scrollRef = useRef<HTMLDivElement>(null);
  const telegram = userId.startsWith("tg_");

  useEffect(() => {
    api
      .conversation(userId)
      .then(setConv)
      .catch((e: ApiError) => setError(e.message));
  }, [userId]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [conv]);

  const reply = async () => {
    if (!text.trim()) return;
    setSending(true);
    try {
      setConv(await api.staffReply(userId, text.trim()));
      setText("");
      toast(telegram ? "Đã gửi tin qua Telegram" : "Đã gửi, khách sẽ thấy trong khung chat");
      onReplied();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Gửi thất bại", "error");
      api.conversation(userId).then(setConv).catch(() => {});
    } finally {
      setSending(false);
    }
  };

  const name = conv?.customer_name ?? "Khách lạ";
  const staffMode = conv?.mode === "staff";
  const claimed = staffMode && !!conv?.assigned_to; // đã có nhân viên nhận; chưa nhận (khách đang chờ) thì nút là "Tiếp quản"

  const toggleMode = async () => {
    try {
      const c = claimed ? await api.release(userId) : await api.takeover(userId);
      setConv(c);
      toast(claimed ? "Đã trả hội thoại cho bot" : "Bạn đang tiếp quản: bot sẽ không tự trả lời khách này");
      onReplied();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thao tác thất bại", "error");
    }
  };

  return (
    <aside className="card flex max-h-[calc(100dvh-8rem)] min-h-[420px] flex-col overflow-hidden animate-slide-in-right xl:sticky xl:top-16">
      <div className="flex h-12 shrink-0 items-center gap-2.5 border-b border-rule px-3">
        <Avatar name={conv?.customer_name ?? userId} size="size-7" />
        <div className="min-w-0 flex-1">
          <div className="truncate text-[13px] font-semibold leading-tight">{name}</div>
          <div className="num flex items-center gap-1 truncate text-[11px] leading-tight text-muted">
            {telegram && <TelegramIcon className="size-3" />}
            {userId}
            {conv?.customer_id ? ` · ${conv.customer_id}` : ""}
          </div>
        </div>
        {conv && (
          <button
            onClick={toggleMode}
            title={claimed ? "Bot sẽ tự trả lời lại" : "Bot ngừng tự trả lời, bạn chat trực tiếp với khách"}
            className={`${claimed ? "btn-ghost" : "btn-primary"} h-7 px-2.5 text-[12px]`}
          >
            {claimed ? "Trả lại cho bot" : "Tiếp quản"}
          </button>
        )}
        <button onClick={onClose} aria-label="Đóng" className="rounded-[5px] p-1.5 text-muted transition hover:bg-[var(--hover)] hover:text-[var(--ink)]">
          <CloseIcon className="size-4" />
        </button>
      </div>

      <div className="panel flex shrink-0 items-center gap-2 border-b border-rule px-3 py-1.5 text-[12px]">
        {staffMode ? (
          <>
            <span className={`size-1.5 shrink-0 rounded-full ${conv?.assigned_to ? "bg-[var(--active)]" : "bg-amber-500"}`} />
            <span className="min-w-0 flex-1 truncate">
              {conv?.assigned_to ? `${conv.assigned_to} đang tiếp quản · bot tạm dừng` : "Khách đang chờ nhân viên · trả lời hoặc bấm Tiếp quản"}
            </span>
          </>
        ) : (
          <>
            <span className="size-1.5 shrink-0 rounded-full bg-emerald-500" />
            <span className="min-w-0 flex-1 text-muted">Bot đang trả lời</span>
          </>
        )}
        <label className="flex cursor-pointer select-none items-center gap-1.5 text-muted">
          <input type="checkbox" checked={showTrace} onChange={(e) => setShowTrace(e.target.checked)} className="accent-[var(--active)]" />
          Vết xử lý
        </label>
      </div>

      <div ref={scrollRef} className="scroll-thin min-h-0 flex-1 overflow-y-auto">
        {error && (
          <div className="flex items-center gap-2 px-3 py-3 text-[13px]">
            <span className="size-1.5 rounded-full bg-red-500" />
            {error}
          </div>
        )}
        {!conv && !error && (
          <div className="space-y-3 p-3">
            {[0, 1, 2].map((i) => (
              <div key={i} className="skeleton h-12" />
            ))}
          </div>
        )}
        {conv?.messages.length === 0 && <div className="px-3 py-8 text-center text-[13px] text-muted">Chưa có tin nhắn.</div>}
        {conv?.messages.map((m, i) => <Entry key={i} m={m} showTrace={showTrace} />)}
      </div>

      <div className="shrink-0 border-t border-rule p-3">
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) reply();
          }}
          rows={3}
          placeholder={telegram ? "Trả lời khách (gửi qua Telegram)…" : "Trả lời khách (hiện trong khung chat của khách)…"}
          className="field resize-none"
        />
        <div className="mt-2 flex items-center justify-between">
          <span className="num text-[11px] text-muted">Ctrl+Enter</span>
          <button onClick={reply} disabled={sending || !text.trim()} className="btn-primary">
            <SendIcon className="size-3.5" />
            {sending ? "Đang gửi…" : "Gửi với tư cách nhân viên"}
          </button>
        </div>
      </div>
    </aside>
  );
}

function Entry({ m, showTrace }: { m: Message; showTrace: boolean }) {
  const who = m.role === "staff" && m.staff_name ? m.staff_name : ROLE_LABEL[m.role];
  return (
    <div className={`border-b border-rule px-3 py-2.5 ${m.role === "user" ? "" : "bg-[var(--hover)]"}`}>
      <div className="flex items-baseline gap-2">
        <span className="text-[12.5px] font-semibold">{who}</span>
        {m.role === "staff" && <span className="text-[11.5px] text-muted">nhân viên</span>}
        {m.ts && <span className="num ml-auto text-[11px] text-muted">{fmtClock(m.ts)}</span>}
      </div>
      <div className="mt-0.5 whitespace-pre-wrap break-words text-[13px] leading-relaxed">{m.content}</div>
      {showTrace && m.role === "assistant" && m.trace && <TraceLine t={m.trace} turnId={m.turn_id} />}
    </div>
  );
}

// Một dòng mono: route → agents · conf · latency · tokens · calls (+ chấm trạng thái nếu chuyển nhân viên / lỗi)
function TraceLine({ t, turnId }: { t: TurnTrace; turnId?: string | null }) {
  const route = t.intents.join("+") || "—";
  const items: [string, string][] = [
    ["agents", t.agents.length ? t.agents.join(",") : "—"],
    ["conf", t.confidence == null ? "—" : t.confidence.toFixed(2)],
    ["latency", t.latency_ms == null ? "—" : t.latency_ms >= 1000 ? `${(t.latency_ms / 1000).toFixed(1)}s` : `${t.latency_ms}ms`],
    ["tokens", t.tokens == null ? "—" : t.tokens.toLocaleString("en-US")],
    ["calls", t.llm_calls == null ? "—" : String(t.llm_calls)],
  ];
  return (
    <div className="num mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-muted" title={turnId ? `turn ${turnId}` : undefined}>
      <span className="text-[var(--ink)]">{route}</span>
      {items.map(([k, v]) => (
        <span key={k}>
          {k} <span className="text-[var(--ink)]">{v}</span>
        </span>
      ))}
      {t.escalated && (
        <span className="inline-flex items-center gap-1">
          <span className="size-1.5 rounded-full bg-amber-500" />
          escalated
        </span>
      )}
      {t.failed && (
        <span className="inline-flex items-center gap-1">
          <span className="size-1.5 rounded-full bg-red-500" />
          error
        </span>
      )}
      {t.trace_url && (
        <a href={t.trace_url} target="_blank" rel="noopener noreferrer" className="text-[var(--active)] hover:underline">
          trace ↗
        </a>
      )}
    </div>
  );
}
