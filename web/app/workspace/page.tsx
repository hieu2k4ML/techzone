"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen,
  Brain,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  FileText,
  Frown,
  Hand,
  Inbox,
  Meh,
  Package,
  Pencil,
  RotateCcw,
  Search,
  Send,
  ShoppingBag,
  Smile,
  Sparkles,
  Wallet,
  Wrench,
  X,
  XCircle,
} from "lucide-react";
import { TelegramIcon } from "@/components/icons";
import { CaseSection } from "@/components/ops/CaseSection";
import type { Case } from "@/lib/ops";
import { useToast } from "@/components/ui";
import { api, ApiError, fmtClock, session, vnd } from "@/lib/api";
import { demoData, type DemoData } from "@/lib/demo";
import { ORDER_STATUS } from "@/lib/orders";
import type { Conversation, ConversationSummary, Customer, Message, Order, SuggestOut, TurnTrace } from "@/lib/types";
import {
  agentChain,
  agentLabel,
  AGENTS,
  displayName,
  type Filter,
  initials,
  memberTier,
  needsHuman,
  pastel,
  relTime,
  statusChip,
  stepLabel,
  yearSpend,
} from "@/lib/workspace";

// Workspace 3 cột cho nhân viên: danh sách hội thoại · luồng hội thoại + agent · hồ sơ & ngữ cảnh.
// Dữ liệu thật từ API; /workspace?demo=1 dùng bộ dữ liệu mẫu chỉ nằm ở frontend (không ghi gì vào DB).

const CARD = "rounded-xl border border-slate-200/80 bg-white shadow-[0_1px_3px_rgba(0,0,0,0.04)] dark:border-white/10 dark:bg-[#111316]";
const AGENT_ICON: Record<string, typeof Sparkles> = {
  triage: Sparkles,
  order: Package,
  product: ShoppingBag,
  tech: Wrench,
  refund: Wallet,
  rag: BookOpen,
};

export default function WorkspacePage() {
  return (
    <Suspense>
      <Workspace />
    </Suspense>
  );
}

function Workspace() {
  const params = useSearchParams();
  const router = useRouter();
  const demo = params.get("demo") === "1";
  const toast = useToast();

  const [ready, setReady] = useState(false);
  const [demoState, setDemoState] = useState<DemoData | null>(null);
  const [list, setList] = useState<ConversationSummary[] | null>(null);
  const [selected, setSelected] = useState<string | null>(params.get("c")); // ?c=<mã hội thoại>: mở thẳng (vd. từ tab Bằng chứng)
  const [conv, setConv] = useState<Conversation | null>(null);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [orders, setOrders] = useState<Order[]>([]);
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");

  // ---------- nạp dữ liệu ----------
  useEffect(() => {
    if (demo) {
      const d = demoData();
      setDemoState(d);
      setList(d.list);
      setCustomers(d.customers);
      setOrders(d.orders);
      setSelected(d.list.find((c) => c.mode === "staff" && !c.assigned_to)?.user_id ?? d.list[0]?.user_id ?? null);
      setReady(true);
      return;
    }
    if (!session.token()) {
      router.replace("/staff/login?next=/workspace");
      return;
    }
    setReady(true);
  }, [demo, router]);

  const loadList = useCallback(async () => {
    if (demo) return;
    try {
      const l = await api.conversations();
      setList(l);
      setSelected((s) => s ?? l.find(needsHuman)?.user_id ?? l[0]?.user_id ?? null);
    } catch (e) {
      if (e instanceof ApiError && e.status !== 401) toast(e.message, "error");
    }
  }, [demo, toast]);

  useEffect(() => {
    if (!ready || demo) return;
    loadList();
    Promise.all([api.customers(), api.orders()])
      .then(([c, o]) => {
        setCustomers(c);
        setOrders(o);
      })
      .catch(() => {});
    const id = setInterval(loadList, 10_000);
    return () => clearInterval(id);
  }, [ready, demo, loadList]);

  const loadConv = useCallback(async () => {
    if (!selected) return setConv(null);
    if (demo) return setConv(demoState?.conversations[selected] ?? null);
    try {
      setConv(await api.conversation(selected));
    } catch {
      /* thử lại ở lần sau */
    }
  }, [selected, demo, demoState]);

  useEffect(() => {
    setConv(null);
    loadConv();
    if (demo) return;
    const id = setInterval(() => document.visibilityState === "visible" && loadConv(), 5000);
    return () => clearInterval(id);
  }, [loadConv, demo]);

  // ---------- thao tác ----------
  const updateDemo = (c: Conversation) => {
    setDemoState((d) => (d ? { ...d, conversations: { ...d.conversations, [c.user_id]: c } } : d));
    setList((l) =>
      (l ?? []).map((x) =>
        x.user_id === c.user_id
          ? { ...x, mode: c.mode, assigned_to: c.assigned_to, last_message: c.messages.at(-1)?.content ?? x.last_message, message_count: c.messages.length, updated_at: new Date().toISOString() }
          : x,
      ),
    );
    setConv(c);
  };

  const sendReply = async (text: string) => {
    if (!conv || !text.trim()) return false;
    if (demo) {
      updateDemo({
        ...conv,
        mode: "staff",
        assigned_to: "bạn",
        messages: [...conv.messages, { role: "staff", content: text.trim(), ts: new Date().toISOString(), staff_name: "Bạn" }],
      });
      toast("Đã gửi (chế độ demo, không gửi thật)");
      return true;
    }
    try {
      setConv(await api.staffReply(conv.user_id, text.trim()));
      toast(conv.user_id.startsWith("tg_") ? "Đã gửi qua Telegram" : "Đã gửi, khách thấy ngay trong khung chat");
      loadList();
      return true;
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Gửi thất bại", "error");
      return false;
    }
  };

  const toggleMode = async () => {
    if (!conv) return;
    const claimed = conv.mode === "staff" && !!conv.assigned_to;
    if (demo) {
      updateDemo({ ...conv, mode: claimed ? "bot" : "staff", assigned_to: claimed ? null : "bạn" });
      return;
    }
    try {
      setConv(claimed ? await api.release(conv.user_id) : await api.takeover(conv.user_id));
      toast(claimed ? "Đã trả hội thoại cho AI" : "Bạn đang tiếp quản, AI tạm dừng trả lời");
      loadList();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thao tác thất bại", "error");
    }
  };

  // ---------- lọc ----------
  const counts = useMemo(() => {
    const l = list ?? [];
    return { all: l.length, ai: l.filter((c) => !needsHuman(c)).length, human: l.filter(needsHuman).length };
  }, [list]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (list ?? [])
      .filter((c) => (filter === "all" ? true : filter === "ai" ? !needsHuman(c) : needsHuman(c)))
      .filter((c) => !q || [c.customer_name, c.user_id, c.last_message, c.customer_id].some((v) => v?.toLowerCase().includes(q)));
  }, [list, filter, query]);

  const summary = list?.find((c) => c.user_id === selected) ?? null;
  const customer = customers.find((c) => c.customer_id === (conv?.customer_id ?? summary?.customer_id)) ?? null;
  const customerOrders = orders.filter((o) => customer && o.customer_id === customer.customer_id).sort((a, b) => b.created_at.localeCompare(a.created_at));

  if (!ready) return null;

  return (
    <div className="-mx-4 -my-6 bg-[#F8FAFC] p-3 sm:-mx-6 sm:p-4 md:h-[calc(100dvh-3rem)] dark:bg-[var(--paper)]">
      <div className="grid h-full gap-4 md:grid-cols-[260px_minmax(0,1fr)] xl:grid-cols-[280px_minmax(0,1fr)_320px]">
        <ConversationList
          demo={demo}
          items={shown}
          loading={list === null}
          counts={counts}
          filter={filter}
          setFilter={setFilter}
          query={query}
          setQuery={setQuery}
          selected={selected}
          onSelect={setSelected}
        />
        <Thread
          key={selected ?? "none"}
          conv={conv}
          summary={summary}
          suggestion={demo && selected ? demoState?.suggestions[selected] : undefined}
          onSend={sendReply}
          onToggleMode={toggleMode}
          demo={demo}
        />
        <ContextPanel
          conv={conv}
          summary={summary}
          customer={customer}
          orders={customerOrders}
          satisfaction={demo && customer ? demoState?.profiles[customer.customer_id] : undefined}
          demoCase={demo ? (selected ? demoState?.cases[selected] ?? null : null) : undefined}
        />
      </div>
    </div>
  );
}

// =====================================================================================
// Cột trái: danh sách hội thoại
// =====================================================================================
function ConversationList({
  demo,
  items,
  loading,
  counts,
  filter,
  setFilter,
  query,
  setQuery,
  selected,
  onSelect,
}: {
  demo: boolean;
  items: ConversationSummary[];
  loading: boolean;
  counts: Record<Filter, number>;
  filter: Filter;
  setFilter: (f: Filter) => void;
  query: string;
  setQuery: (q: string) => void;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const tabs: { key: Filter; label: string }[] = [
    { key: "all", label: "Tất cả" },
    { key: "ai", label: "AI xử lý" },
    { key: "human", label: "Cần người" },
  ];
  return (
    <aside className={`${CARD} flex max-h-80 min-h-0 flex-col md:max-h-none`}>
      <div className="space-y-3 border-b border-slate-100 p-4 dark:border-white/5">
        <div className="flex items-center justify-between">
          <h2 className="text-[15px] font-semibold text-slate-900 dark:text-slate-100">Hội thoại</h2>
          {demo ? (
            <Link href="/workspace" className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-700 ring-1 ring-amber-200/70 hover:bg-amber-100">
              Demo · thoát
            </Link>
          ) : (
            <span className="text-[12px] tabular-nums text-slate-400">{counts.all}</span>
          )}
        </div>
        <label className="relative block">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-slate-400" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Tìm khách, mã đơn, nội dung…"
            className="h-9 w-full rounded-lg border border-slate-200 bg-slate-50/60 pl-9 pr-3 text-[13px] outline-none transition placeholder:text-slate-400 focus:border-blue-400 focus:bg-white focus:ring-4 focus:ring-blue-500/10 dark:border-white/10 dark:bg-white/5"
          />
        </label>
        <div className="flex gap-1 rounded-lg bg-slate-100/80 p-1 dark:bg-white/5">
          {tabs.map((t) => (
            <button
              key={t.key}
              onClick={() => setFilter(t.key)}
              className={`flex flex-1 items-center justify-center gap-1 whitespace-nowrap rounded-md px-1.5 py-1 text-[12px] font-medium transition ${
                filter === t.key
                  ? "bg-white text-slate-900 shadow-[0_1px_2px_rgba(0,0,0,0.06)] dark:bg-white/10 dark:text-white"
                  : "text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
              }`}
            >
              {t.label}
              <span className={`tabular-nums ${filter === t.key ? "text-blue-600 dark:text-blue-400" : "text-slate-400"}`}>{counts[t.key]}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="scroll-thin min-h-0 flex-1 space-y-1 overflow-y-auto p-2">
        {loading &&
          [0, 1, 2, 3].map((i) => (
            <div key={i} className="flex gap-3 p-3">
              <div className="size-9 animate-pulse rounded-full bg-slate-100 dark:bg-white/5" />
              <div className="flex-1 space-y-2">
                <div className="h-3 w-2/3 animate-pulse rounded bg-slate-100 dark:bg-white/5" />
                <div className="h-3 w-full animate-pulse rounded bg-slate-100 dark:bg-white/5" />
              </div>
            </div>
          ))}
        {!loading && items.length === 0 && (
          <div className="px-4 py-10 text-center text-[13px] text-slate-500">
            <Inbox className="mx-auto mb-2 size-5 text-slate-300" />
            Không có hội thoại nào
            {!demo && (
              <Link href="/workspace?demo=1" className="mt-2 block font-medium text-blue-600 hover:underline">
                Xem bản demo
              </Link>
            )}
          </div>
        )}
        {items.map((c) => {
          const name = displayName(c);
          const chip = statusChip(c);
          const active = c.user_id === selected;
          return (
            <button
              key={c.user_id}
              onClick={() => onSelect(c.user_id)}
              className={`flex w-full gap-3 rounded-lg p-3 text-left transition ${
                active ? "bg-blue-50/70 ring-1 ring-blue-100 dark:bg-blue-500/10 dark:ring-blue-500/20" : "hover:bg-slate-50 dark:hover:bg-white/[0.03]"
              }`}
            >
              <span className={`grid size-9 shrink-0 place-items-center rounded-full text-[12px] font-semibold ${pastel(name)}`}>{initials(name)}</span>
              <span className="min-w-0 flex-1">
                <span className="flex items-baseline gap-2">
                  <span className="truncate text-[13.5px] font-semibold text-slate-900 dark:text-slate-100">{name}</span>
                  {c.channel === "telegram" && <TelegramIcon className="size-3 shrink-0 text-sky-500" />}
                  <span className="ml-auto shrink-0 text-[11.5px] tabular-nums text-slate-400">{relTime(c.updated_at)}</span>
                </span>
                <span className="mt-0.5 block truncate text-[12.5px] text-slate-500 dark:text-slate-400">
                  {c.last_role === "staff" ? "Bạn: " : c.last_role === "assistant" ? "AI: " : ""}
                  {c.last_message ?? "—"}
                </span>
                <span className={`mt-1.5 inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ${chip.tone}`}>{chip.label}</span>
              </span>
            </button>
          );
        })}
      </div>
    </aside>
  );
}

// =====================================================================================
// Cột giữa: luồng hội thoại + agent
// =====================================================================================
function Thread({
  conv,
  summary,
  suggestion,
  onSend,
  onToggleMode,
  demo,
}: {
  conv: Conversation | null;
  summary: ConversationSummary | null;
  suggestion?: string;
  onSend: (text: string) => Promise<boolean>;
  onToggleMode: () => void;
  demo: boolean;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const count = conv?.messages.length ?? 0;
  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [count]);

  if (!summary) {
    return (
      <section className={`${CARD} grid min-h-[60vh] place-items-center p-8 text-center md:min-h-0`}>
        <div>
          <Sparkles className="mx-auto size-6 text-blue-500" />
          <div className="mt-3 text-[15px] font-semibold text-slate-900 dark:text-slate-100">Chọn một hội thoại</div>
          <p className="mt-1 text-[13px] text-slate-500">Luồng trao đổi giữa khách, các AI agent và nhân viên sẽ hiện ở đây.</p>
        </div>
      </section>
    );
  }

  const name = displayName(summary);
  const claimed = conv?.mode === "staff" && !!conv.assigned_to;
  const waiting = conv?.mode === "staff" && !conv.assigned_to;
  const chip = statusChip({
    ...summary,
    mode: conv?.mode ?? summary.mode,
    assigned_to: conv?.assigned_to ?? summary.assigned_to,
    escalated: conv?.escalated ?? summary.escalated,
  });

  return (
    <section className={`${CARD} flex min-h-[70vh] min-w-0 flex-col md:min-h-0`}>
      <header className="flex items-center gap-3 border-b border-slate-100 px-5 py-3.5 dark:border-white/5">
        <span className={`grid size-9 shrink-0 place-items-center rounded-full text-[12px] font-semibold ${pastel(name)}`}>{initials(name)}</span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h2 className="truncate text-[15px] font-semibold text-slate-900 dark:text-slate-100">{name}</h2>
            <span className={`hidden rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 sm:inline-flex ${chip.tone}`}>{chip.label}</span>
          </div>
          <div className="flex items-center gap-1.5 text-[12px] text-slate-500">
            {summary.channel === "telegram" ? <TelegramIcon className="size-3 text-sky-500" /> : null}
            {summary.channel === "telegram" ? "Telegram" : "Web chat"}
            <span className="text-slate-300">·</span>
            <span className="truncate tabular-nums">{summary.customer_id ?? summary.user_id}</span>
          </div>
        </div>
        <button
          onClick={onToggleMode}
          disabled={!conv}
          className={`inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-[12.5px] font-medium transition disabled:opacity-50 ${
            claimed
              ? "border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 dark:border-white/10 dark:bg-transparent dark:text-slate-200"
              : "bg-blue-600 text-white hover:bg-blue-700"
          }`}
        >
          {claimed ? <RotateCcw className="size-3.5" /> : <Hand className="size-3.5" />}
          {claimed ? "Trả lại cho AI" : "Tiếp quản"}
        </button>
      </header>

      <div ref={scrollRef} className="scroll-thin min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-5">
        {!conv && [0, 1, 2].map((i) => <div key={i} className={`h-16 animate-pulse rounded-2xl bg-slate-100 dark:bg-white/5 ${i % 2 ? "ml-16" : "mr-16"}`} />)}
        {conv?.messages.map((m, i) => <Entry key={i} m={m} customerName={name} />)}
        {waiting && (
          <div className="flex justify-center">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-orange-50 px-3 py-1 text-[12px] font-medium text-orange-700 ring-1 ring-orange-200/70">
              <Hand className="size-3.5" /> Khách đang chờ nhân viên phản hồi
            </span>
          </div>
        )}
      </div>

      <Composer
        key={summary.user_id}
        userId={summary.user_id}
        messageCount={count}
        suggestion={suggestion}
        channel={summary.channel}
        claimed={!!claimed}
        demo={demo}
        onSend={onSend}
      />
    </section>
  );
}

function Entry({ m, customerName }: { m: Message; customerName: string }) {
  if (m.role === "user") {
    return (
      <div className="flex max-w-[80%] gap-2.5">
        <span className={`mt-0.5 grid size-7 shrink-0 place-items-center rounded-full text-[10.5px] font-semibold ${pastel(customerName)}`}>
          {initials(customerName)}
        </span>
        <div>
          <div className="whitespace-pre-wrap rounded-2xl rounded-tl-md bg-[#F1F5F9] px-4 py-2.5 text-[14px] leading-relaxed text-slate-800 dark:bg-white/[0.06] dark:text-slate-100">
            {m.content}
          </div>
          {m.ts && <div className="mt-1 pl-1 text-[11px] tabular-nums text-slate-400">{fmtClock(m.ts)}</div>}
        </div>
      </div>
    );
  }
  if (m.role === "staff") {
    return (
      <div className="ml-auto flex max-w-[80%] flex-col items-end">
        <div className="mb-1 pr-1 text-[11.5px] font-medium text-slate-500">{m.staff_name ?? "Nhân viên"} · Nhân viên</div>
        <div className="whitespace-pre-wrap rounded-2xl rounded-tr-md bg-blue-600 px-4 py-2.5 text-[14px] leading-relaxed text-white">{m.content}</div>
        {m.ts && <div className="mt-1 pr-1 text-[11px] tabular-nums text-slate-400">{fmtClock(m.ts)}</div>}
      </div>
    );
  }
  return (
    <div className="space-y-3">
      {m.trace?.steps && m.trace.steps.length > 0 && <CoordinationBar t={m.trace} />}
      <AiMessage m={m} />
    </div>
  );
}

function AiMessage({ m }: { m: Message }) {
  const [open, setOpen] = useState(false);
  const chain = m.trace ? agentChain(m.trace) : ["triage"];
  return (
    <div className="max-w-[88%] border-l-2 border-indigo-500/70 pl-4">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="inline-flex flex-wrap items-center gap-1 text-[12px] font-medium text-indigo-700 dark:text-indigo-300">
          <Sparkles className="size-3.5" />
          {chain.map((a, i) => (
            <span key={a + i} className="inline-flex items-center gap-1">
              {i > 0 && <span className="text-indigo-300">→</span>}
              {agentLabel(a)}
            </span>
          ))}
        </span>
        {m.ts && <span className="text-[11px] tabular-nums text-slate-400">{fmtClock(m.ts)}</span>}
        {m.trace && (
          <button
            onClick={() => setOpen((o) => !o)}
            className="ml-auto inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11.5px] font-medium text-slate-500 transition hover:bg-indigo-50 hover:text-indigo-700 dark:hover:bg-indigo-500/10"
          >
            <Brain className="size-3.5" />
            {open ? "Ẩn suy luận" : "Xem suy luận"}
            <ChevronDown className={`size-3 transition ${open ? "rotate-180" : ""}`} />
          </button>
        )}
      </div>
      <div className="mt-1.5 whitespace-pre-wrap text-[14px] leading-relaxed text-slate-800 dark:text-slate-100">{m.content}</div>
      {open && m.trace && <Reasoning t={m.trace} />}
    </div>
  );
}

// Thanh ngang: các bước agent đã phối hợp trong lượt này
function CoordinationBar({ t }: { t: TurnTrace }) {
  const steps = (t.steps ?? []).filter((s) => s.agent !== "supervisor");
  if (!steps.length) return null;
  const refund = steps.some((s) => s.tool === "create_refund_request" || (s.tool === "action.request" && String(s.input.action).startsWith("refund")));
  const final = t.escalated ? (refund ? "Đề xuất hoàn tiền · chờ duyệt" : "Chuyển nhân viên") : "Đã trả lời khách";
  return (
    <div className="flex justify-center">
      <div className="inline-flex max-w-full flex-wrap items-center justify-center gap-x-2 gap-y-1 rounded-2xl border border-slate-200/80 bg-white px-3.5 py-1.5 text-[12px] text-slate-600 shadow-[0_1px_3px_rgba(0,0,0,0.04)] dark:border-white/10 dark:bg-white/[0.03] dark:text-slate-300">
        {steps.map((s, i) => (
          <span key={i} className="inline-flex items-center gap-1.5">
            {i > 0 && <ChevronRight className="size-3 text-slate-300" />}
            {s.ok ? <CheckCircle2 className="size-3.5 text-emerald-500" /> : <XCircle className="size-3.5 text-rose-500" />}
            {stepLabel(s)}
          </span>
        ))}
        <span className="inline-flex items-center gap-1.5">
          <ChevronRight className="size-3 text-slate-300" />
          {t.escalated ? <Hand className="size-3.5 text-orange-500" /> : <CheckCircle2 className="size-3.5 text-blue-600" />}
          <span className="font-medium text-slate-800 dark:text-slate-100">{final}</span>
        </span>
      </div>
    </div>
  );
}

function Reasoning({ t }: { t: TurnTrace }) {
  const plan = t.steps?.find((s) => s.tool === "supervisor.plan");
  const metrics: [string, string][] = [
    ["Ý định", t.intents.join(", ") || "—"],
    ["Độ tự tin", t.confidence == null ? "—" : `${Math.round(t.confidence * 100)}%`],
    ["Độ trễ", t.latency_ms == null ? "—" : `${(t.latency_ms / 1000).toFixed(1)}s`],
    ["Token", t.tokens == null ? "—" : t.tokens.toLocaleString("vi-VN")],
  ];
  return (
    <div className="mt-3 rounded-lg border border-slate-200/80 bg-slate-50/70 p-3.5 dark:border-white/10 dark:bg-white/[0.03]">
      {plan && (
        <div className="mb-3 border-b border-slate-200/80 pb-2.5 text-[12.5px] dark:border-white/10">
          <span className="font-medium text-indigo-700 dark:text-indigo-300">Supervisor quyết định: </span>
          <span className="text-slate-700 dark:text-slate-200">{String(plan.input.reason ?? "")}</span>
        </div>
      )}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {metrics.map(([k, v]) => (
          <div key={k}>
            <div className="text-[11px] text-slate-500">{k}</div>
            <div className="font-mono text-[12.5px] tabular-nums text-slate-800 dark:text-slate-100">{v}</div>
          </div>
        ))}
      </div>
      {(t.steps?.length ?? 0) > 0 && (
        <ol className="mt-3 space-y-2 border-t border-slate-200/80 pt-3 dark:border-white/10">
          {t.steps!.map((s, i) => (
            <li key={i} className="flex gap-2 text-[12.5px]">
              {s.ok ? <CheckCircle2 className="mt-0.5 size-3.5 shrink-0 text-emerald-500" /> : <XCircle className="mt-0.5 size-3.5 shrink-0 text-rose-500" />}
              <div className="min-w-0">
                <div className="text-slate-800 dark:text-slate-100">
                  <span className="font-medium">{AGENTS[s.agent]?.short ?? s.agent}</span>
                  <span className="text-slate-400"> · </span>
                  {stepLabel(s)}
                </div>
                <div className="truncate font-mono text-[11px] text-slate-500">
                  {s.tool}({Object.entries(s.input).map(([k, v]) => `${k}=${typeof v === "string" ? `"${v}"` : v}`).join(", ")})
                </div>
              </div>
            </li>
          ))}
        </ol>
      )}
      {t.failed && <div className="mt-3 text-[12px] text-rose-600">Có agent gặp lỗi trong lượt này.</div>}
    </div>
  );
}

function Composer({
  userId,
  messageCount,
  suggestion,
  channel,
  claimed,
  demo,
  onSend,
}: {
  userId: string;
  messageCount: number;
  suggestion?: string;
  channel: string;
  claimed: boolean;
  demo: boolean;
  onSend: (text: string) => Promise<boolean>;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  // Demo: một gợi ý dựng sẵn ở frontend. Thật: bấm "AI gợi ý" để backend soạn 2–3 bản nháp có trích nguồn.
  const [draft, setDraft] = useState<SuggestOut | null>(() =>
    demo && suggestion
      ? { user_id: userId, summary: "", next_action: null, suggestions: [{ label: "Gợi ý", text: suggestion, sources: [] }], customer: null, documents: [], based_on: messageCount, generated_at: "" }
      : null,
  );
  const [pick, setPick] = useState(0);
  const [loading, setLoading] = useState(false);
  const [suggestError, setSuggestError] = useState<string | null>(null);
  const ref = useRef<HTMLTextAreaElement>(null);

  const send = async (t: string) => {
    setBusy(true);
    const ok = await onSend(t);
    setBusy(false);
    if (ok) {
      setText("");
      setDraft(null);
    }
  };

  const generate = async () => {
    if (demo || loading) return;
    setLoading(true);
    setSuggestError(null);
    try {
      setDraft(await api.suggestReply(userId));
      setPick(0);
    } catch (e) {
      setSuggestError(e instanceof ApiError ? e.message : "Chưa soạn được gợi ý");
    } finally {
      setLoading(false);
    }
  };

  const current = draft?.suggestions[pick] ?? draft?.suggestions[0];
  const stale = !!draft && !demo && messageCount > draft.based_on;

  return (
    <div className="border-t border-slate-100 p-4 dark:border-white/5">
      <div className="rounded-xl border border-slate-200 bg-white shadow-[0_1px_3px_rgba(0,0,0,0.04)] transition focus-within:border-blue-300 focus-within:ring-4 focus-within:ring-blue-500/10 dark:border-white/10 dark:bg-white/[0.02]">
        {loading && (
          <div className="m-2 mb-0 space-y-2 rounded-lg border border-indigo-100 bg-indigo-50/60 p-3 dark:border-indigo-500/20 dark:bg-indigo-500/10">
            <div className="flex items-center gap-1.5 text-[12px] font-medium text-indigo-700 dark:text-indigo-300">
              <Sparkles className="size-3.5 animate-pulse" /> AI đang đọc hội thoại, đơn hàng và chính sách…
            </div>
            <div className="h-3 w-11/12 animate-pulse rounded bg-indigo-100/80 dark:bg-white/10" />
            <div className="h-3 w-3/4 animate-pulse rounded bg-indigo-100/80 dark:bg-white/10" />
          </div>
        )}
        {!loading && draft && current && (
          <div className="m-2 mb-0 rounded-lg border border-indigo-100 bg-indigo-50/60 p-3 dark:border-indigo-500/20 dark:bg-indigo-500/10">
            <div className="flex items-center gap-1.5 text-[12px] font-medium text-indigo-700 dark:text-indigo-300">
              <Sparkles className="size-3.5" /> Gợi ý trả lời từ AI
              {stale && (
                <button onClick={generate} className="ml-2 rounded-full bg-amber-50 px-2 py-px text-[11px] font-medium text-amber-700 ring-1 ring-amber-200/70 hover:bg-amber-100">
                  Có tin mới · soạn lại
                </button>
              )}
              <span className="ml-auto flex items-center gap-0.5">
                {!demo && (
                  <button onClick={generate} className="rounded p-0.5 text-indigo-400 hover:bg-indigo-100 hover:text-indigo-700" aria-label="Soạn lại" title="Soạn lại">
                    <RotateCcw className="size-3.5" />
                  </button>
                )}
                <button onClick={() => setDraft(null)} className="rounded p-0.5 text-indigo-400 hover:bg-indigo-100 hover:text-indigo-700" aria-label="Ẩn gợi ý">
                  <X className="size-3.5" />
                </button>
              </span>
            </div>
            {draft.summary && (
              <p className="mt-1.5 text-[12px] text-slate-500 dark:text-slate-400">
                <span className="font-medium text-slate-600 dark:text-slate-300">Khách cần: </span>
                {draft.summary}
                {draft.next_action && (
                  <>
                    <span className="text-slate-300"> · </span>
                    <span className="font-medium text-slate-600 dark:text-slate-300">Nên làm: </span>
                    {draft.next_action}
                  </>
                )}
              </p>
            )}
            {draft.suggestions.length > 1 && (
              <div className="mt-2 flex flex-wrap gap-1" role="tablist">
                {draft.suggestions.map((s, i) => (
                  <button
                    key={i}
                    role="tab"
                    aria-selected={i === pick}
                    onClick={() => setPick(i)}
                    className={`rounded-md px-2 py-0.5 text-[11.5px] font-medium transition ${
                      i === pick
                        ? "bg-white text-indigo-700 shadow-[0_1px_2px_rgba(0,0,0,0.06)] ring-1 ring-indigo-200 dark:bg-white/10 dark:text-indigo-200 dark:ring-indigo-500/30"
                        : "text-slate-500 hover:text-indigo-700"
                    }`}
                  >
                    {s.label}
                  </button>
                ))}
              </div>
            )}
            <p className="mt-2 whitespace-pre-wrap text-[13px] leading-relaxed text-slate-700 dark:text-slate-200">{current.text}</p>
            {current.sources.length > 0 && (
              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-slate-400">Căn cứ:</span>
                {current.sources.map((s) => {
                  const cls =
                    "inline-flex max-w-[16rem] items-center gap-1 truncate rounded-md bg-white px-1.5 py-0.5 text-[11px] text-slate-600 ring-1 ring-slate-200 dark:bg-white/5 dark:text-slate-300 dark:ring-white/10";
                  return s.url ? (
                    <a key={s.id} href={s.url} target="_blank" rel="noreferrer" className={`${cls} hover:text-blue-600`} title={s.source}>
                      <FileText className="size-3 shrink-0" />
                      <span className="truncate">{s.source}</span>
                      <ExternalLink className="size-2.5 shrink-0" />
                    </a>
                  ) : (
                    <span key={s.id} className={cls} title={s.source}>
                      <FileText className="size-3 shrink-0" />
                      <span className="truncate">{s.source}</span>
                    </span>
                  );
                })}
              </div>
            )}
            <div className="mt-2.5 flex gap-2">
              <button
                onClick={() => send(current.text)}
                disabled={busy}
                className="inline-flex h-7 items-center gap-1.5 rounded-md bg-blue-600 px-2.5 text-[12px] font-medium text-white transition hover:bg-blue-700 disabled:opacity-50"
              >
                <Send className="size-3" /> Gửi gợi ý này
              </button>
              <button
                onClick={() => {
                  setText(current.text);
                  setDraft(null);
                  setTimeout(() => ref.current?.focus(), 0);
                }}
                className="inline-flex h-7 items-center gap-1.5 rounded-md border border-slate-200 bg-white px-2.5 text-[12px] font-medium text-slate-700 transition hover:bg-slate-50 dark:border-white/10 dark:bg-transparent dark:text-slate-200"
              >
                <Pencil className="size-3" /> Chỉnh sửa
              </button>
            </div>
          </div>
        )}
        {suggestError && !loading && (
          <div className="m-2 mb-0 flex items-center gap-2 rounded-lg bg-rose-50 px-3 py-1.5 text-[12px] text-rose-700 dark:bg-rose-500/10 dark:text-rose-300">
            {suggestError}
            <button onClick={() => setSuggestError(null)} className="ml-auto rounded p-0.5 hover:bg-rose-100" aria-label="Đóng">
              <X className="size-3.5" />
            </button>
          </div>
        )}
        <textarea
          ref={ref}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && text.trim()) send(text);
          }}
          rows={3}
          placeholder={channel === "telegram" ? "Trả lời khách qua Telegram…" : "Trả lời khách, tin hiện ngay trong khung chat của khách…"}
          className="block w-full resize-none bg-transparent px-4 py-3 text-[14px] text-slate-800 outline-none placeholder:text-slate-400 dark:text-slate-100"
        />
        <div className="flex items-center gap-3 px-3 pb-3">
          {!demo && (
            <button
              onClick={generate}
              disabled={loading}
              title="AI soạn 2–3 bản nháp dựa trên hội thoại, đơn hàng và chính sách"
              className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border border-indigo-200 bg-indigo-50 px-2.5 text-[12px] font-medium text-indigo-700 transition hover:bg-indigo-100 disabled:opacity-60 dark:border-indigo-500/30 dark:bg-indigo-500/10 dark:text-indigo-300"
            >
              <Sparkles className={`size-3.5 ${loading ? "animate-pulse" : ""}`} /> {loading ? "Đang soạn…" : "AI gợi ý"}
            </button>
          )}
          <span className="text-[11.5px] text-slate-400">
            {claimed ? "Bạn đang tiếp quản" : "Gửi tin sẽ tiếp quản hội thoại"}
            {demo && " · demo, không gửi thật"}
          </span>
          <span className="ml-auto hidden text-[11px] text-slate-400 sm:inline">Ctrl + Enter</span>
          <button
            onClick={() => send(text)}
            disabled={busy || !text.trim()}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-blue-600 px-3.5 text-[13px] font-medium text-white transition hover:bg-blue-700 disabled:bg-slate-200 disabled:text-slate-400 dark:disabled:bg-white/10"
          >
            <Send className="size-3.5" /> {busy ? "Đang gửi…" : "Gửi"}
          </button>
        </div>
      </div>
    </div>
  );
}

// =====================================================================================
// Cột phải: hồ sơ & ngữ cảnh
// =====================================================================================
function ContextPanel({
  conv,
  summary,
  customer,
  orders,
  satisfaction,
  demoCase,
}: {
  conv: Conversation | null;
  summary: ConversationSummary | null;
  customer: Customer | null;
  orders: Order[];
  satisfaction?: { satisfaction: "happy" | "neutral" | "unhappy"; note?: string };
  demoCase?: Case | null;
}) {
  const traces = (conv?.messages ?? []).filter((m) => m.role === "assistant" && m.trace).map((m) => m.trace!);

  // Agent đã tham gia: số lượt và độ tự tin định tuyến trung bình của các lượt có agent đó
  const agents = useMemo(() => {
    const acc = new Map<string, { turns: number; conf: number[] }>();
    for (const t of traces)
      for (const a of agentChain(t)) {
        const v = acc.get(a) ?? { turns: 0, conf: [] };
        v.turns += 1;
        if (t.confidence != null && !t.failed) v.conf.push(t.confidence); // lượt lỗi: confidence không có nghĩa
        acc.set(a, v);
      }
    return [...acc.entries()].map(([a, v]) => ({ agent: a, turns: v.turns, conf: v.conf.length ? v.conf.reduce((x, y) => x + y, 0) / v.conf.length : null }));
  }, [traces]);

  const refs = useMemo(() => {
    const seen = new Map<string, { source: string; url?: string | null }>();
    for (const t of traces) for (const s of t.steps ?? []) for (const r of s.refs) if (!seen.has(r.source)) seen.set(r.source, r);
    return [...seen.values()];
  }, [traces]);

  if (!summary) return <aside className={`${CARD} hidden xl:block`} />;
  const name = customer?.name ?? displayName(summary);
  const spend = yearSpend(orders);
  const tier = memberTier(spend);

  return (
    <aside className={`${CARD} scroll-thin hidden min-h-0 overflow-y-auto xl:block`}>
      <Section title="Khách hàng">
        <div className="flex items-center gap-3">
          <span className={`grid size-11 shrink-0 place-items-center rounded-full text-[14px] font-semibold ${pastel(name)}`}>{initials(name)}</span>
          <div className="min-w-0">
            <div className="truncate text-[14.5px] font-semibold text-slate-900 dark:text-slate-100">{name}</div>
            <div className="truncate text-[12px] tabular-nums text-slate-500">
              {customer ? `${customer.customer_id} · ${customer.phone}` : "Chưa đăng nhập tài khoản"}
            </div>
          </div>
        </div>
        {customer ? (
          <>
            <div className="mt-4 grid grid-cols-2 gap-2">
              <Stat label="Hạng thành viên">
                <span className={`inline-flex rounded-full px-2 py-0.5 text-[11.5px] font-medium ring-1 ${tier.tone}`}>{tier.label}</span>
              </Stat>
              <Stat label="Chi tiêu 12 tháng">
                <span className="text-[13.5px] font-semibold tabular-nums text-slate-900 dark:text-slate-100">{vnd(spend)}</span>
              </Stat>
              <Stat label="Số đơn">
                <span className="text-[13.5px] font-semibold tabular-nums text-slate-900 dark:text-slate-100">{orders.length}</span>
              </Stat>
              <Stat label="Kênh">
                <span className="text-[13px] text-slate-700 dark:text-slate-200">{summary.channel === "telegram" ? "Telegram" : "Web chat"}</span>
              </Stat>
            </div>
            <div className="mt-3 rounded-lg border border-slate-100 p-3 dark:border-white/5">
              <div className="text-[11.5px] text-slate-500">Mức độ hài lòng</div>
              <Mood value={satisfaction?.satisfaction} />
              {satisfaction?.note && <div className="mt-1.5 text-[12px] text-slate-500">{satisfaction.note}</div>}
            </div>
          </>
        ) : (
          <p className="mt-3 text-[12.5px] leading-relaxed text-slate-500">
            Khách chat ẩn danh trên {summary.channel === "telegram" ? "Telegram" : "web"}. Bot chỉ tra đơn sau khi khách xác thực số điện thoại.
          </p>
        )}
      </Section>

      {orders.length > 0 && (
        <Section title="Đơn hàng gần đây">
          <ul className="space-y-2">
            {orders.slice(0, 3).map((o) => {
              const st = ORDER_STATUS[o.status as keyof typeof ORDER_STATUS];
              return (
                <li key={o.order_id} className="rounded-lg border border-slate-100 px-3 py-2 dark:border-white/5">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-[12px] font-medium text-slate-800 dark:text-slate-100">{o.order_id}</span>
                    <span className="ml-auto text-[12px] font-medium tabular-nums text-slate-700 dark:text-slate-200">{vnd(o.total)}</span>
                  </div>
                  <div className="mt-0.5 flex items-center gap-2 text-[12px] text-slate-500">
                    <span className="truncate">{o.items.map((it) => it.name).join(", ")}</span>
                    <span className="ml-auto shrink-0">{st?.label ?? o.status}</span>
                  </div>
                </li>
              );
            })}
          </ul>
        </Section>
      )}

      <Section title="Ca xử lý & phê duyệt">
        <CaseSection key={summary.user_id} userId={summary.user_id} demoCase={demoCase} />
      </Section>

      <Section title="Agent đã tham gia">
        {agents.length === 0 ? (
          <p className="text-[12.5px] text-slate-500">Chưa có lượt AI nào có dữ liệu xử lý.</p>
        ) : (
          <ul className="space-y-3">
            {agents.map((a) => {
              const Icon = AGENT_ICON[a.agent] ?? Sparkles;
              const pct = a.conf == null ? null : Math.round(a.conf * 100);
              return (
                <li key={a.agent} className="flex items-center gap-3">
                  <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-300">
                    <Icon className="size-4" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-baseline gap-2">
                      <span className="truncate text-[13px] font-medium text-slate-800 dark:text-slate-100">{agentLabel(a.agent)}</span>
                      <span className="text-[11.5px] text-slate-400">{a.turns} lượt</span>
                      <span className="ml-auto text-[12px] font-semibold tabular-nums text-slate-700 dark:text-slate-200">{pct == null ? "—" : `${pct}%`}</span>
                    </div>
                    <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-white/10">
                      <div
                        className={`h-full rounded-full ${pct != null && pct < 60 ? "bg-orange-400" : "bg-blue-600"}`}
                        style={{ width: `${pct ?? 0}%` }}
                      />
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
        <p className="mt-3 text-[11px] leading-relaxed text-slate-400">Độ tự tin: mức chắc chắn của bước định tuyến ở các lượt có agent tham gia.</p>
      </Section>

      <Section title="Tài liệu tham chiếu" last>
        {refs.length === 0 ? (
          <p className="text-[12.5px] text-slate-500">Chưa tra cứu tài liệu nào.</p>
        ) : (
          <ul className="space-y-1.5">
            {refs.map((r) => {
              const parts = r.source.split(" > ");
              const body = (
                <>
                  <FileText className="mt-0.5 size-4 shrink-0 text-slate-400" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px] font-medium text-slate-800 dark:text-slate-100">{parts[parts.length - 1]}</span>
                    {parts.length > 1 && <span className="block truncate text-[11.5px] text-slate-500">{parts.slice(0, -1).join(" › ")}</span>}
                  </span>
                  {r.url && <ExternalLink className="mt-0.5 size-3.5 shrink-0 text-slate-400" />}
                </>
              );
              return (
                <li key={r.source}>
                  {r.url ? (
                    <a href={r.url} target="_blank" rel="noreferrer" className="flex gap-2.5 rounded-lg p-2 transition hover:bg-slate-50 dark:hover:bg-white/[0.03]">
                      {body}
                    </a>
                  ) : (
                    <div className="flex gap-2.5 rounded-lg p-2">{body}</div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </Section>
    </aside>
  );
}

function Section({ title, children, last }: { title: string; children: React.ReactNode; last?: boolean }) {
  return (
    <section className={`p-5 ${last ? "" : "border-b border-slate-100 dark:border-white/5"}`}>
      <h3 className="mb-3 text-[11px] font-semibold uppercase tracking-[0.08em] text-slate-500">{title}</h3>
      {children}
    </section>
  );
}

function Stat({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="rounded-lg bg-slate-50 px-3 py-2 dark:bg-white/[0.03]">
      <div className="mb-1 text-[11px] text-slate-500">{label}</div>
      {children}
    </div>
  );
}

function Mood({ value }: { value?: "happy" | "neutral" | "unhappy" }) {
  const items = [
    { key: "unhappy", Icon: Frown, label: "Không hài lòng", on: "bg-rose-50 text-rose-600 ring-rose-200" },
    { key: "neutral", Icon: Meh, label: "Bình thường", on: "bg-amber-50 text-amber-600 ring-amber-200" },
    { key: "happy", Icon: Smile, label: "Hài lòng", on: "bg-emerald-50 text-emerald-600 ring-emerald-200" },
  ] as const;
  const current = items.find((i) => i.key === value);
  return (
    <div className="mt-1.5 flex items-center gap-1.5">
      {items.map(({ key, Icon, label, on }) => (
        <span
          key={key}
          title={label}
          className={`grid size-7 place-items-center rounded-full ring-1 transition ${value === key ? on : "text-slate-300 ring-transparent dark:text-slate-600"}`}
        >
          <Icon className="size-4" />
        </span>
      ))}
      <span className="ml-1 text-[12.5px] font-medium text-slate-700 dark:text-slate-200">{current?.label ?? "Chưa có đánh giá"}</span>
    </div>
  );
}
