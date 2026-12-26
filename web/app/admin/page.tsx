"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { AnalyticsPanel } from "@/components/AnalyticsPanel";
import { Badge, type Tone } from "@/components/Badge";
import { ConversationPanel } from "@/components/ConversationPanel";
import { ChatIcon, InboxIcon, MoneyIcon, RefreshIcon, SparkIcon, TelegramIcon, TicketIcon, UserIcon } from "@/components/icons";
import { EvalPanel } from "@/components/evals/EvalPanel";
import { EvidencePanel } from "@/components/evidence/EvidencePanel";
import { AuditPanel } from "@/components/AuditPanel";
import { PaymentsPanel } from "@/components/PaymentsPanel";
import { ComplaintClustersPanel } from "@/components/insights/ComplaintClustersPanel";
import { JourneyPanel } from "@/components/insights/JourneyPanel";
import { KnowledgeGraphPanel } from "@/components/insights/KnowledgeGraphPanel";
import { SatisfactionPanel } from "@/components/insights/SatisfactionPanel";
import { ValuePanel } from "@/components/insights/ValuePanel";
import { ApprovalsPanel } from "@/components/ops/ApprovalsPanel";
import { CasesPanel } from "@/components/ops/CasesPanel";
import { KnowledgeGapsPanel } from "@/components/ops/KnowledgeGapsPanel";
import { ProactivePanel } from "@/components/ops/ProactivePanel";
import { RootCausePanel } from "@/components/ops/RootCausePanel";
import { SupervisorPanel } from "@/components/ops/SupervisorPanel";
import { CustomersPanel, OrdersPanel } from "@/components/OrdersPanel";
import { ProductsPanel } from "@/components/ProductsPanel";
import { ChangePasswordModal, StaffPanel } from "@/components/StaffPanel";
import { AnimatedNumber, Avatar, Modal, useToast } from "@/components/ui";
import { api, ApiError, fmtTime, session, vnd } from "@/lib/api";
import type { ConversationSummary, RefundRequest, Staff, Stats, Ticket, TicketStatus } from "@/lib/types";

type Tab = "tickets" | "refunds" | "conversations" | "orders" | "products" | "customers" | "analytics" | "staff"
  | "approvals" | "cases" | "proactive" | "rca" | "gaps" | "supervisor"
  | "priority" | "graph" | "journey" | "clusters" | "satisfaction" | "evals" | "evidence" | "audit" | "payments";
// Nhóm "AI vận hành": các workflow / capability mà Supervisor gọi
const OPS_TABS: Tab[] = ["approvals", "cases", "proactive", "rca", "gaps", "supervisor"];
// Nhóm "Phân tích khách hàng" (app/insights): Knowledge Graph, hành trình ý định, giá trị + ưu tiên, cụm khiếu nại, hài lòng
const INSIGHT_TABS: Tab[] = ["priority", "graph", "journey", "clusters", "satisfaction"];

const TICKET_STATUS: Record<TicketStatus, { label: string; tone: Tone }> = {
  open: { label: "Mới", tone: "blue" },
  in_progress: { label: "Đang xử lý", tone: "amber" },
  resolved: { label: "Đã xong", tone: "green" },
};

const REFUND_STATUS: Record<string, { label: string; tone: Tone }> = {
  pending_human_review: { label: "Chờ duyệt", tone: "amber" },
  approved_pending_return: { label: "Đã duyệt, chờ trả hàng", tone: "green" },
  rejected: { label: "Từ chối", tone: "slate" },
};

const REASON: Record<string, string> = {
  defective: "Lỗi nhà sản xuất",
  wrong_item: "Giao sai",
  damaged_in_shipping: "Hư hỏng vận chuyển",
  change_of_mind: "Đổi ý",
};

export default function AdminPage() {
  const router = useRouter();
  const [me, setMe] = useState<Staff | null>(null);

  // Chưa đăng nhập: về trang đăng nhập. Có token: hỏi lại /auth/me để chắc token còn hạn và quyền còn đúng.
  useEffect(() => {
    if (!session.token()) {
      router.replace("/staff/login?next=/admin");
      return;
    }
    setMe(session.staff());
    api.me().then(setMe).catch(() => {});
  }, [router]);

  if (!me) {
    return (
      <div className="space-y-4">
        <div className="skeleton h-10 w-72" />
        <div className="skeleton h-28" />
      </div>
    );
  }
  return <Dashboard me={me} />;
}

function Dashboard({ me }: { me: Staff }) {
  const router = useRouter();
  const toast = useToast();
  const [changingPw, setChangingPw] = useState(false);
  const [tab, setTab] = useState<Tab>("tickets");
  const [stats, setStats] = useState<Stats | null>(null);
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [refunds, setRefunds] = useState<RefundRequest[]>([]);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [openUser, setOpenUser] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [deciding, setDeciding] = useState<{ r: RefundRequest; action: "approve" | "reject" } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [s, t, r, c] = await Promise.all([api.stats(), api.tickets(), api.refunds(), api.conversations()]);
      setStats(s);
      setTickets(t);
      setRefunds(r);
      setConversations(c);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Lỗi tải dữ liệu");
    } finally {
      setLoading(false);
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(load, 10_000);
    return () => clearInterval(id);
  }, [load]);

  const setTicketStatus = async (id: string, status: TicketStatus) => {
    try {
      await api.updateTicket(id, status);
      toast(`Phiếu ${id}: ${TICKET_STATUS[status].label}`);
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Cập nhật thất bại", "error");
    }
    load();
  };

  const decide = async (note: string) => {
    if (!deciding) return;
    const { r, action } = deciding;
    try {
      await api.decideRefund(r.request_id, action, note || null);
      toast(action === "approve" ? `Đã duyệt hoàn ${vnd(r.amount)} cho ${r.order_id}` : `Đã từ chối yêu cầu ${r.request_id}`);
      setDeciding(null);
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Thao tác thất bại", "error");
    }
    load();
  };

  const tabs: { key: Tab; label: string; count?: number; icon: typeof TicketIcon }[] = [
    { key: "tickets", label: "Phiếu hỗ trợ", count: tickets.length, icon: TicketIcon },
    { key: "refunds", label: "Hoàn tiền", count: refunds.length, icon: MoneyIcon },
    { key: "conversations", label: "Hội thoại", count: conversations.length, icon: ChatIcon },
    { key: "orders", label: "Đơn hàng", icon: InboxIcon },
    { key: "payments", label: "Thanh toán & đối soát", icon: MoneyIcon },
    { key: "products", label: "Sản phẩm", icon: InboxIcon },
    { key: "customers", label: "Khách hàng", icon: UserIcon },
    { key: "evidence", label: "Bằng chứng", icon: InboxIcon },
    { key: "analytics", label: "Thống kê", icon: SparkIcon },
    ...(me.role === "admin"
      ? [{ key: "staff" as Tab, label: "Nhân viên", icon: UserIcon, count: stats?.pending_staff ? stats.pending_staff : undefined },
         { key: "audit" as Tab, label: "Nhật ký bảo mật", icon: TicketIcon }]
      : []),
    { key: "approvals", label: "Phê duyệt", icon: TicketIcon, count: stats?.pending_approvals || undefined },
    { key: "cases", label: "Ca tự động", icon: ChatIcon, count: stats?.open_cases || undefined },
    { key: "proactive", label: "Chủ động", icon: InboxIcon, count: stats?.open_alerts || undefined },
    { key: "rca", label: "Nguyên nhân gốc", icon: SparkIcon },
    { key: "gaps", label: "Lỗ hổng tri thức", icon: SparkIcon },
    { key: "supervisor", label: "Supervisor", icon: SparkIcon },
    { key: "priority", label: "Giá trị & ưu tiên", icon: MoneyIcon },
    { key: "graph", label: "Knowledge Graph", icon: SparkIcon },
    { key: "journey", label: "Hành trình ý định", icon: ChatIcon },
    { key: "clusters", label: "Cụm khiếu nại", icon: InboxIcon },
    { key: "satisfaction", label: "Dự báo hài lòng", icon: UserIcon },
    { key: "evals", label: "Đánh giá AI", icon: SparkIcon },
  ];

  const logout = () => {
    session.clear();
    router.replace("/staff/login");
  };

  return (
    <div className="-mx-4 -my-6 grid min-h-[calc(100dvh-3rem)] sm:-mx-6 lg:grid-cols-[224px_minmax(0,1fr)]">
      {/* ---------- thanh bên ---------- */}
      <aside className="panel hidden border-r border-rule lg:flex lg:flex-col">
        <div className="border-b border-rule p-2">
          <AccountMenu me={me} onChangePassword={() => setChangingPw(true)} onLogout={logout} />
        </div>
        <nav className="flex-1 space-y-px p-2">
          <Link
            href="/workspace"
            className="mb-2 flex h-9 w-full items-center gap-2.5 rounded-[6px] bg-blue-600 px-2.5 text-[13px] font-medium text-white transition hover:bg-blue-700"
          >
            <ChatIcon className="size-4" />
            <span className="flex-1">Mở Workspace</span>
            <span aria-hidden>→</span>
          </Link>
          {tabs.filter((t) => !OPS_TABS.includes(t.key) && !INSIGHT_TABS.includes(t.key) && t.key !== "evals").map((t) => (
            <SideItem key={t.key} t={t} active={t.key === tab} onClick={() => setTab(t.key)} />
          ))}
          <div className="px-2.5 pb-1 pt-4 text-[11px] font-medium uppercase tracking-[0.06em] text-muted">AI vận hành</div>
          {tabs.filter((t) => OPS_TABS.includes(t.key)).map((t) => (
            <SideItem key={t.key} t={t} active={t.key === tab} onClick={() => setTab(t.key)} />
          ))}
          <div className="px-2.5 pb-1 pt-4 text-[11px] font-medium uppercase tracking-[0.06em] text-muted">Phân tích khách hàng</div>
          {tabs.filter((t) => INSIGHT_TABS.includes(t.key)).map((t) => (
            <SideItem key={t.key} t={t} active={t.key === tab} onClick={() => setTab(t.key)} />
          ))}
          <div className="px-2.5 pb-1 pt-4 text-[11px] font-medium uppercase tracking-[0.06em] text-muted">Chất lượng AI</div>
          {tabs.filter((t) => t.key === "evals").map((t) => (
            <SideItem key={t.key} t={t} active={t.key === tab} onClick={() => setTab(t.key)} />
          ))}
        </nav>
        <div className="flex items-center gap-2 border-t border-rule px-4 py-3 text-[12px] text-muted">
          <span className={`size-1.5 rounded-full ${error ? "bg-red-500" : "bg-emerald-500"}`} />
          {error ? "Mất kết nối" : "Tự cập nhật mỗi 10 giây"}
        </div>
      </aside>

      {/* ---------- nội dung ---------- */}
      <div className="min-w-0 px-4 py-5 sm:px-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="text-[12px] text-muted">Dashboard / {tabs.find((t) => t.key === tab)?.label}</div>
            <h1 className="mt-0.5 text-[18px] font-semibold tracking-[-0.01em]">{tabs.find((t) => t.key === tab)?.label}</h1>
          </div>
          <div className="flex items-center gap-2">
            {error && <Badge tone="red">{error}</Badge>}
            <button onClick={load} className="btn-ghost">
              <RefreshIcon className={`size-3.5 ${loading ? "animate-spin" : ""}`} /> Làm mới
            </button>
            <div className="lg:hidden">
              <AccountMenu me={me} onChangePassword={() => setChangingPw(true)} onLogout={logout} compact />
            </div>
          </div>
        </div>

        {/* Mục điều hướng trên màn nhỏ */}
        <div className="scroll-thin -mx-4 mt-3 flex gap-1 overflow-x-auto border-b border-rule px-4 lg:hidden">
          {tabs.map((t) => (
            <button
              key={t.key}
              onClick={() => setTab(t.key)}
              className={`relative whitespace-nowrap px-2 py-2 text-[13px] font-medium ${t.key === tab ? "text-[var(--ink)]" : "text-muted"}`}
            >
              {t.label}
              {t.count !== undefined && <span className="num ml-1.5 text-[11px] text-muted">{t.count}</span>}
              {t.key === tab && <span className="absolute inset-x-2 -bottom-px h-[2px] bg-[var(--active)]" />}
            </button>
          ))}
        </div>

        <StatStrip stats={stats} onOpenConversations={() => setTab("conversations")} />

        <div className={`mt-5 grid items-start gap-5 ${openUser ? "xl:grid-cols-[minmax(0,1fr)_440px]" : ""}`}>
          <div key={tab} className="card scroll-thin min-w-0 overflow-x-auto animate-fade-up">
            {tab === "evidence" ? (
              <EvidencePanel />
            ) : tab === "evals" ? (
              <EvalPanel isAdmin={me?.role === "admin"} />
            ) : tab === "approvals" ? (
              <ApprovalsPanel onChanged={load} />
            ) : tab === "cases" ? (
              <CasesPanel />
            ) : tab === "proactive" ? (
              <ProactivePanel onChanged={load} />
            ) : tab === "rca" ? (
              <RootCausePanel />
            ) : tab === "gaps" ? (
              <KnowledgeGapsPanel />
            ) : tab === "supervisor" ? (
              <SupervisorPanel />
            ) : tab === "priority" ? (
              <ValuePanel />
            ) : tab === "graph" ? (
              <KnowledgeGraphPanel />
            ) : tab === "journey" ? (
              <JourneyPanel />
            ) : tab === "clusters" ? (
              <ComplaintClustersPanel />
            ) : tab === "satisfaction" ? (
              <SatisfactionPanel />
            ) : tab === "orders" ? (
              <OrdersPanel />
            ) : tab === "products" ? (
              <ProductsPanel me={me} />
            ) : tab === "customers" ? (
              <CustomersPanel />
            ) : tab === "analytics" ? (
              <AnalyticsPanel />
            ) : tab === "audit" ? (
              <AuditPanel />
            ) : tab === "payments" ? (
              <PaymentsPanel isAdmin={me.role === "admin"} />
            ) : tab === "staff" ? (
              <StaffPanel me={me} onChanged={load} />
            ) : !loaded ? (
              <SkeletonTable />
            ) : tab === "tickets" ? (
              <Table
                head={["Mã phiếu", "Loại", "Nội dung", "Khách", "Tạo lúc", "SLA", "Trạng thái", ""]}
                empty="Chưa có phiếu nào"
                rows={tickets.map((t) => [
                  <span key="id" className="num text-[12px] font-medium">{t.ticket_id}</span>,
                  <Badge key="type" tone={t.type === "human_handoff" ? "amber" : "slate"}>
                    {t.type === "human_handoff" ? "Chuyển nhân viên" : "Kỹ thuật"}
                  </Badge>,
                  <span key="c" className="line-clamp-2 max-w-xs">{t.summary ?? t.reason}</span>,
                  <span key="u" className="text-[12px]">
                    {t.customer_id ? <span className="num">{t.customer_id}</span> : <span className="text-muted">—</span>}
                    <br />
                    <span className="num text-[11.5px] text-muted">{t.channel_user_id}</span>
                  </span>,
                  <span key="time" className="num whitespace-nowrap text-[12px] text-muted">{fmtTime(t.created_at)}</span>,
                  <Sla key="sla" created={t.created_at} done={t.status === "resolved"} />,
                  <StatusSelect key="s" value={t.status} onChange={(s) => setTicketStatus(t.ticket_id, s)} />,
                  t.channel_user_id ? (
                    <button key="v" onClick={() => setOpenUser(t.channel_user_id)} className="whitespace-nowrap text-[12.5px] font-medium text-active hover:underline">
                      Mở hội thoại
                    </button>
                  ) : null,
                ])}
              />
            ) : tab === "refunds" ? (
              <Table
                head={["Mã", "Đơn", "Lý do", "Số tiền", "Tạo lúc", "Trạng thái", ""]}
                empty="Chưa có yêu cầu hoàn tiền"
                rows={refunds.map((r) => [
                  <span key="id" className="num text-[12px] font-medium">{r.request_id}</span>,
                  <span key="o" className="num text-[12px]">
                    {r.order_id}
                    <br />
                    <span className="text-muted">{r.customer_id}</span>
                  </span>,
                  <span key="r">
                    {REASON[r.reason] ?? r.reason}
                    {r.opened ? <span className="text-muted"> · đã mở hộp</span> : ""}
                  </span>,
                  <span key="a" className="font-medium tabular-nums">{vnd(r.amount)}</span>,
                  <span key="t" className="num whitespace-nowrap text-[12px] text-muted">{fmtTime(r.created_at)}</span>,
                  <span key="s" className="space-y-1">
                    <Badge tone={REFUND_STATUS[r.status]?.tone}>{REFUND_STATUS[r.status]?.label ?? r.status}</Badge>
                    {r.staff_note && <div className="text-[12px] text-muted">{r.staff_note}</div>}
                  </span>,
                  r.status === "pending_human_review" ? (
                    <span key="act" className="flex gap-1.5">
                      <button onClick={() => setDeciding({ r, action: "approve" })} className="btn-primary h-7 px-2.5 text-[12px]">
                        Duyệt
                      </button>
                      <button onClick={() => setDeciding({ r, action: "reject" })} className="btn-ghost h-7 px-2.5 text-[12px]">
                        Từ chối
                      </button>
                    </span>
                  ) : null,
                ])}
              />
            ) : (
              <Table
                head={["Khách", "Kênh", "Trạng thái", "Tin nhắn cuối", "Số tin", "Cập nhật", ""]}
                empty="Chưa có hội thoại"
                rows={conversations.map((c) => [
                  <button key="u" onClick={() => setOpenUser(c.user_id)} className="group flex items-center gap-2.5 text-left">
                    <Avatar name={c.customer_name ?? "Khách lạ"} size="size-7" />
                    <span className="min-w-0">
                      <span className="block font-medium group-hover:text-active">{c.customer_name ?? "Khách lạ"}</span>
                      <span className="num block text-[11.5px] text-muted">{c.user_id}</span>
                    </span>
                  </button>,
                  <span key="ch" className="inline-flex items-center gap-1.5 whitespace-nowrap text-[12.5px] text-muted">
                    {c.channel === "telegram" ? (
                      <>
                        <TelegramIcon className="size-3.5" /> Telegram
                      </>
                    ) : (
                      "Web"
                    )}
                  </span>,
                  c.mode === "staff" && !c.assigned_to ? (
                    <Badge key="m" tone="amber" dot>
                      Chờ nhân viên nhận
                    </Badge>
                  ) : c.mode === "staff" ? (
                    <Badge key="m" tone="blue">
                      {c.assigned_to} đang xử lý
                    </Badge>
                  ) : c.escalated ? (
                    <Badge key="m" tone="amber">
                      Đã chuyển nhân viên
                    </Badge>
                  ) : (
                    <span key="m" className="text-[12.5px] text-muted">
                      Bot
                    </span>
                  ),
                  <span key="l" className="line-clamp-1 max-w-md text-muted">{c.last_message}</span>,
                  <span key="n" className="num text-[12px]">{c.message_count}</span>,
                  <span key="t" className="num whitespace-nowrap text-[12px] text-muted">{fmtTime(c.updated_at)}</span>,
                  <button key="v" onClick={() => setOpenUser(c.user_id)} className="text-[12.5px] font-medium text-active hover:underline">
                    Mở
                  </button>,
                ])}
              />
            )}
          </div>

          {openUser && <ConversationPanel key={openUser} userId={openUser} onClose={() => setOpenUser(null)} onReplied={load} />}
        </div>
      </div>

      <DecisionModal deciding={deciding} onClose={() => setDeciding(null)} onSubmit={decide} />
      <ChangePasswordModal open={changingPw} onClose={() => setChangingPw(false)} />
    </div>
  );
}

// ------------------------------------------------------------------ thành phần
type TabItem<T extends string> = { key: T; label: string; count?: number; icon: typeof TicketIcon };

function SideItem<T extends string>({ t, active, onClick }: { t: TabItem<T>; active: boolean; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      className={`flex h-8 w-full items-center gap-2.5 rounded-[6px] px-2.5 text-left text-[13px] transition-colors ${
        active ? "bg-[var(--surface)] font-medium text-[var(--ink)] ring-1 ring-[var(--rule)]" : "text-muted hover:bg-[var(--hover)] hover:text-[var(--ink)]"
      }`}
    >
      <t.icon className={`size-4 ${active ? "text-active" : ""}`} />
      <span className="flex-1">{t.label}</span>
      {t.count !== undefined && <span className="num text-[11px] text-muted">{t.count}</span>}
    </button>
  );
}

function AccountMenu({ me, onChangePassword, onLogout, compact }: { me: Staff; onChangePassword: () => void; onLogout: () => void; compact?: boolean }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const close = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        className={`flex items-center gap-2.5 rounded-[6px] text-left transition hover:bg-[var(--hover)] ${compact ? "p-1" : "w-full px-2 py-1.5"}`}
      >
        <Avatar name={me.name} size="size-7" />
        {!compact && (
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[13px] font-medium leading-tight">{me.name}</span>
            <span className="block text-[11.5px] leading-tight text-muted">{me.role === "admin" ? "Quản trị viên" : "Nhân viên"}</span>
          </span>
        )}
      </button>
      {open && (
        <div className={`card absolute z-30 mt-1 w-48 overflow-hidden bg-[var(--surface)] p-1 animate-pop-in ${compact ? "right-0" : "left-0"}`}>
          <button onClick={() => { setOpen(false); onChangePassword(); }} className="row-hover w-full rounded-[4px] px-2.5 py-1.5 text-left text-[13px]">
            Đổi mật khẩu
          </button>
          <button onClick={onLogout} className="row-hover w-full rounded-[4px] px-2.5 py-1.5 text-left text-[13px] text-red-600 dark:text-red-400">
            Đăng xuất
          </button>
        </div>
      )}
    </div>
  );
}

// Dải số liệu gọn: mỗi ô nhãn + số; ô "khách chờ" có chấm hổ phách và lối tắt khi có người chờ
function StatStrip({ stats, onOpenConversations }: { stats: Stats | null; onOpenConversations: () => void }) {
  const waiting = stats?.waiting_handoff;
  const cells: { label: string; value?: number; dot?: string; action?: React.ReactNode }[] = [
    {
      label: "Khách chờ nhân viên",
      value: waiting,
      dot: waiting ? "bg-amber-500" : undefined,
      action: waiting ? (
        <button onClick={onOpenConversations} className="text-[12px] font-medium text-active hover:underline">
          Xem
        </button>
      ) : undefined,
    },
    { label: "Phiếu chưa xong", value: stats?.open_tickets },
    { label: "Hoàn tiền chờ duyệt", value: stats?.pending_refunds, dot: stats?.pending_refunds ? "bg-amber-500" : undefined },
    { label: "Thao tác chờ phê duyệt", value: stats?.pending_approvals, dot: stats?.pending_approvals ? "bg-amber-500" : undefined },
  ];
  return (
    <section className="card mt-4 grid grid-cols-2 md:grid-cols-4">
      {cells.map((c, i) => (
        <div
          key={c.label}
          className={`border-rule px-4 py-3 ${i % 2 === 1 ? "border-l" : ""} ${i >= 2 ? "border-t md:border-t-0" : ""} ${i === 2 ? "md:border-l" : ""}`}
        >
          <div className="flex items-center gap-1.5 text-[12px] text-muted">
            {c.dot && <span className={`size-1.5 rounded-full ${c.dot}`} />}
            {c.label}
            {c.action && <span className="ml-auto">{c.action}</span>}
          </div>
          <div className="mt-1 text-[22px] font-semibold tabular-nums tracking-[-0.01em]">
            {c.value === undefined ? <span className="skeleton inline-block h-6 w-10 align-middle" /> : <AnimatedNumber value={c.value} />}
          </div>
        </div>
      ))}
    </section>
  );
}

// SLA phản hồi phiếu: quá SLA_MINUTES mà chưa xong thì chấm đỏ (nguy cơ trễ SLA)
const SLA_MINUTES = 30;

function Sla({ created, done }: { created: string; done: boolean }) {
  if (done) return <span className="text-[12px] text-muted">—</span>;
  const mins = Math.max(0, Math.floor((Date.now() - new Date(created).getTime()) / 60000));
  const age = mins < 60 ? `${mins}m` : mins < 1440 ? `${Math.floor(mins / 60)}h${String(mins % 60).padStart(2, "0")}m` : `${Math.floor(mins / 1440)}d`;
  const risk = mins >= SLA_MINUTES;
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-[12px]" title={risk ? `Quá SLA ${SLA_MINUTES} phút` : `Trong SLA ${SLA_MINUTES} phút`}>
      <span className={`size-1.5 rounded-full ${risk ? "bg-red-500" : "bg-slate-300 dark:bg-slate-600"}`} />
      <span className={`num ${risk ? "" : "text-muted"}`}>{age}</span>
    </span>
  );
}

function StatusSelect({ value, onChange }: { value: TicketStatus; onChange: (s: TicketStatus) => void }) {
  const dot = { open: "bg-[var(--active)]", in_progress: "bg-amber-500", resolved: "bg-emerald-500" }[value];
  return (
    <span className="relative inline-flex items-center">
      <span className={`pointer-events-none absolute left-2 size-1.5 rounded-full ${dot}`} />
      <select
        value={value}
        onChange={(e) => onChange(e.target.value as TicketStatus)}
        className="h-7 cursor-pointer rounded-[5px] border border-rule bg-[var(--surface)] pl-5 pr-2 text-[12.5px] outline-none transition hover:border-[var(--rule-strong)] focus:border-[var(--active)]"
      >
        {Object.entries(TICKET_STATUS).map(([v, s]) => (
          <option key={v} value={v}>
            {s.label}
          </option>
        ))}
      </select>
    </span>
  );
}

function DecisionModal({
  deciding,
  onClose,
  onSubmit,
}: {
  deciding: { r: RefundRequest; action: "approve" | "reject" } | null;
  onClose: () => void;
  onSubmit: (note: string) => Promise<void>;
}) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => setNote(""), [deciding]);
  if (!deciding) return null;
  const { r, action } = deciding;
  const approve = action === "approve";
  return (
    <Modal open onClose={onClose} title={approve ? "Duyệt hoàn tiền" : "Từ chối hoàn tiền"}>
      <dl className="mb-4 divide-y divide-[var(--rule)] rounded-[6px] border border-rule text-[13px]">
        <div className="flex justify-between px-3 py-2">
          <dt className="text-muted">Đơn hàng</dt>
          <dd className="num">{r.order_id}</dd>
        </div>
        <div className="flex justify-between px-3 py-2">
          <dt className="text-muted">Số tiền</dt>
          <dd className="font-medium tabular-nums">{vnd(r.amount)}</dd>
        </div>
        <div className="flex justify-between gap-4 px-3 py-2">
          <dt className="text-muted">Lý do</dt>
          <dd className="text-right">
            {REASON[r.reason] ?? r.reason}
            {r.opened ? " · đã mở hộp" : ""}
          </dd>
        </div>
      </dl>
      <label className="mb-1.5 block text-[12.5px] font-medium">{approve ? "Ghi chú (tuỳ chọn)" : "Lý do từ chối"}</label>
      <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} maxLength={500} autoFocus className="field resize-none" />
      <div className="mt-4 flex justify-end gap-2">
        <button onClick={onClose} className="btn-ghost">
          Huỷ
        </button>
        <button
          disabled={busy || (!approve && !note.trim())}
          onClick={async () => {
            setBusy(true);
            await onSubmit(note.trim());
            setBusy(false);
          }}
          className="btn-primary"
        >
          {busy ? "Đang lưu…" : approve ? "Duyệt" : "Từ chối"}
        </button>
      </div>
    </Modal>
  );
}

function SkeletonTable() {
  return (
    <div className="space-y-3 p-4">
      {[0, 1, 2, 3, 4].map((i) => (
        <div key={i} className="flex items-center gap-4">
          <div className="skeleton h-4 w-16" />
          <div className="skeleton h-4 w-24" />
          <div className="skeleton h-4 flex-1" />
          <div className="skeleton h-4 w-20" />
        </div>
      ))}
    </div>
  );
}

function Table({ head, rows, empty }: { head: string[]; rows: React.ReactNode[][]; empty: string }) {
  if (rows.length === 0) return <div className="px-4 py-12 text-center text-[13px] text-muted">{empty}</div>;
  return (
    <table className="w-full text-[13px]">
      <thead>
        <tr className="panel border-b border-rule text-left">
          {head.map((h, i) => (
            <th key={i} className="whitespace-nowrap px-3 py-2 text-[12px] font-medium text-muted">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i} className="row-hover border-b border-rule align-top last:border-0">
            {r.map((cell, j) => (
              <td key={j} className="px-3 py-2.5">
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
