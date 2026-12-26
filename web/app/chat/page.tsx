"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  Check,
  ChevronRight,
  CornerDownRight,
  Headset,
  Loader2,
  Package,
  Paperclip,
  RefreshCw,
  RotateCcw,
  Send,
  ShoppingBag,
  Sparkles,
  ThumbsDown,
  X,
  ThumbsUp,
} from "lucide-react";
import { TelegramIcon } from "@/components/icons";
import { api, ApiError, customerSession, fmtClock, listenConversation, uploadEvidence, type ChatStatus } from "@/lib/api";
import type { Channels, Customer, Message, Mode } from "@/lib/types";

// Khung chat cho khách thật: mỗi trình duyệt một hội thoại riêng (mã lưu trong localStorage).
// Khách chỉ thấy agent nào đang trả lời (vai trò), không thấy vết xử lý nội bộ (tool, token...).
// Gửi tin qua SSE: hiện từng bước agent đang làm, câu trả lời hiện dần. Tin nhân viên tự hiện nhờ kênh sự kiện (SSE);
// vẫn hỏi lại thưa để dự phòng khi kênh sự kiện rớt.

const STORAGE_KEY = "techzone_chat_id";

// Bằng chứng ảnh / video (khách đã đăng nhập). Giới hạn khớp cấu hình backend; backend vẫn kiểm tra lại theo nội dung file.
const EVIDENCE_TYPES = ["image/jpeg", "image/png", "image/webp", "video/mp4", "video/quicktime", "video/webm"];
const MAX_IMAGE_MB = 10;
const MAX_VIDEO_MB = 20;
const MAX_FILES = 5;
type Attachment = { key: string; file: File; preview: string | null; state: "uploading" | "done" | "error"; id?: string; error?: string };
const RATED_KEY = "techzone_rated";
const POLL_MS = 30000;
const TYPE_TICK_MS = 16;

// Gợi ý nhanh phía trên ô nhập: bấm là gửi luôn.
// Khách chưa đăng nhập nói chuyện với trợ lý hướng dẫn sử dụng website; đã đăng nhập thì với chatbot CSKH nhiều agent.
const QUICK_REPLIES = ["Tra cứu đơn hàng", "Chính sách bảo hành", "Gặp nhân viên"];
const GUEST_QUICK_REPLIES = ["Cách đăng ký tài khoản", "Xem đơn hàng ở đâu?", "Làm sao gặp nhân viên?"];

// Thẻ hành động bên trái: bấm để điền câu hỏi mẫu vào ô chat
const PROMPT_CARDS = [
  {
    icon: Package,
    title: "Tra đơn tức thì",
    desc: "Hành trình giao hàng, trạng thái thanh toán, mã vận đơn.",
    prompt: "Đơn hàng của mình đang giao tới đâu rồi?",
    guestPrompt: "Làm sao để tra cứu đơn hàng trên website?",
  },
  {
    icon: ShoppingBag,
    title: "Tư vấn sản phẩm",
    desc: "So sánh cấu hình, giá và tồn kho tại từng cửa hàng.",
    prompt: "Tư vấn giúp mình laptop học lập trình dưới 20 triệu.",
    guestPrompt: "Muốn được tư vấn sản phẩm thì làm thế nào?",
  },
  {
    icon: RotateCcw,
    title: "Đổi trả minh bạch",
    desc: "Kiểm tra điều kiện hoàn tiền theo đúng chính sách.",
    prompt: "Sản phẩm bị lỗi trong tuần đầu thì đổi trả thế nào?",
    guestPrompt: "Muốn đổi trả hàng thì cần làm gì trên website?",
  },
  {
    icon: Headset,
    title: "Người thật khi cần",
    desc: "Chuyển cuộc trò chuyện cho nhân viên (8h–21h).",
    prompt: "Mình muốn gặp nhân viên hỗ trợ.",
    guestPrompt: "Làm sao để gặp nhân viên hỗ trợ?",
  },
];

// Vai trò các agent, hiển thị cho khách
const ROLES: Record<string, { label: string; tone: string }> = {
  triage: { label: "Agent Điều phối", tone: "bg-slate-100 text-slate-600 ring-slate-200/70" },
  order: { label: "Agent Tra cứu đơn", tone: "bg-blue-50 text-blue-700 ring-blue-200/70" },
  product: { label: "Agent Tư vấn", tone: "bg-violet-50 text-violet-700 ring-violet-200/70" },
  tech: { label: "Agent Bảo hành", tone: "bg-amber-50 text-amber-700 ring-amber-200/70" },
  refund: { label: "Agent Đổi trả", tone: "bg-rose-50 text-rose-700 ring-rose-200/70" },
  rag: { label: "Agent Chính sách", tone: "bg-emerald-50 text-emerald-700 ring-emerald-200/70" },
  guide: { label: "Agent Hướng dẫn", tone: "bg-sky-50 text-sky-700 ring-sky-200/70" },
  case: { label: "Agent Xử lý yêu cầu", tone: "bg-indigo-50 text-indigo-700 ring-indigo-200/70" },
};
const roleOf = (a: string) => ROLES[a] ?? { label: `Agent ${a}`, tone: ROLES.triage.tone };
const agentsOf = (m: Message) => (m.agents && m.agents.length ? m.agents : ["triage"]);

// Đội ngũ AI chuyên biệt hiển thị ở cột trái
const TEAM = [
  { key: "order", label: "Agent Đơn hàng" },
  { key: "product", label: "Agent Tư vấn" },
  { key: "tech", label: "Agent Bảo hành" },
];

function newId() {
  const rand =
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID().replace(/-/g, "").slice(0, 20)
      : (Math.random().toString(36).slice(2) + Math.random().toString(36).slice(2)).slice(0, 20);
  return `web_${rand}`;
}

function loadId(): string {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved && /^web_[A-Za-z0-9_-]{10,60}$/.test(saved)) return saved; // mã cũ quá ngắn: tạo mã mới
    const id = newId();
    localStorage.setItem(STORAGE_KEY, id);
    return id;
  } catch {
    return newId(); // trình duyệt chặn lưu trữ: hội thoại chỉ sống trong tab này
  }
}

export default function WebChatPage() {
  // Khách đã đăng nhập: hội thoại gắn với tài khoản (cus_<mã>), bot tra được đơn ngay.
  // Khách chưa đăng nhập: hội thoại theo trình duyệt (web_<ngẫu nhiên>), tra đơn phải xác thực SĐT.
  const [userId, setUserId] = useState<string | null>(null);
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [pending, setPending] = useState<string | null>(null); // tin khách vừa gửi, chờ server trả lời
  const [input, setInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [channels, setChannels] = useState<Channels | null>(null);
  const [atBottom, setAtBottom] = useState(true);
  const [mode, setMode] = useState<Mode>("bot");
  const [assignedTo, setAssignedTo] = useState<string | null>(null);
  const [escalated, setEscalated] = useState(false);
  const [rated, setRated] = useState<Record<string, "up" | "down">>({});
  const [handingOff, setHandingOff] = useState(false);
  const [healthy, setHealthy] = useState<boolean | null>(null);
  const [steps, setSteps] = useState<ChatStatus[]>([]); // tiến độ của lượt đang chờ trả lời
  const [typing, setTyping] = useState<{ turnId: string; n: number; len: number } | null>(null); // câu trả lời đang hiện dần
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const uploading = attachments.some((a) => a.state === "uploading");
  const uploaded = attachments.filter((a) => a.state === "done");

  // Chọn file: kiểm tra nhanh ở trình duyệt rồi tải lên ngay (backend kiểm tra lại, phân tích và đối chiếu với đơn)
  const pickFiles = async (list: FileList | null) => {
    if (!list?.length) return;
    const files = Array.from(list).slice(0, Math.max(0, MAX_FILES - attachments.length));
    if (list.length > files.length) setError(`Mỗi lần gửi tối đa ${MAX_FILES} file.`);
    const items: Attachment[] = files.map((file) => {
      const video = file.type.startsWith("video/");
      const limit = video ? MAX_VIDEO_MB : MAX_IMAGE_MB;
      const bad = !EVIDENCE_TYPES.includes(file.type)
        ? "Chỉ nhận ảnh JPG/PNG/WebP hoặc video MP4/MOV/WebM"
        : file.size > limit * 1024 * 1024
          ? `${video ? "Video" : "Ảnh"} tối đa ${limit}MB`
          : undefined;
      return { key: `${file.name}-${file.size}-${Math.random()}`, file, preview: video ? null : URL.createObjectURL(file),
               state: bad ? "error" : "uploading", error: bad };
    });
    setAttachments((prev) => [...prev, ...items]);
    for (const it of items.filter((x) => x.state === "uploading")) {
      try {
        const out = await uploadEvidence(it.file);
        setAttachments((prev) => prev.map((a) => (a.key === it.key ? { ...a, state: "done", id: out.evidence_id } : a)));
      } catch (e) {
        const msg = e instanceof ApiError ? e.message : "Tải lên thất bại";
        setAttachments((prev) => prev.map((a) => (a.key === it.key ? { ...a, state: "error", error: msg } : a)));
      }
    }
    if (fileRef.current) fileRef.current.value = "";
  };

  const removeAttachment = (key: string) =>
    setAttachments((prev) => {
      const a = prev.find((x) => x.key === key);
      if (a?.preview) URL.revokeObjectURL(a.preview);
      return prev.filter((x) => x.key !== key);
    });
  const sendingRef = useRef(false);

  useEffect(() => {
    const sync = () => setCustomer(customerSession.token() ? customerSession.customer() : null);
    sync();
    window.addEventListener("techzone-auth", sync);
    setUserId(loadId());
    api.channels().then(setChannels).catch(() => {});
    api.health().then((h) => setHealthy(!!h.ok)).catch(() => setHealthy(false));
    try {
      setRated(JSON.parse(localStorage.getItem(RATED_KEY) || "{}"));
    } catch {}
    return () => window.removeEventListener("techzone-auth", sync);
  }, []);

  const fetchMessages = useCallback(
    () => (customer ? api.customerMessages() : api.messages(userId!)),
    [customer, userId],
  );

  const apply = (c: { messages: Message[]; mode: Mode; assigned_to: string | null; escalated?: boolean }) => {
    setMessages(c.messages);
    setMode(c.mode);
    setAssignedTo(c.assigned_to);
    setEscalated(!!c.escalated);
  };

  const rate = async (turnId: string, rating: "up" | "down") => {
    if (!userId || rated[turnId]) return;
    const next = { ...rated, [turnId]: rating };
    setRated(next);
    try {
      localStorage.setItem(RATED_KEY, JSON.stringify(next));
    } catch {}
    (customer ? api.customerFeedback(turnId, rating) : api.feedback(userId, turnId, rating)).catch(() => {});
  };

  const handoff = async () => {
    if (!userId || handingOff) return;
    setHandingOff(true);
    setError(null);
    try {
      const r = customer ? await api.customerHandoff() : await api.handoff(userId);
      apply(r.conversation);
      setAtBottom(true);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Chưa chuyển được, anh/chị thử lại giúp em nhé.");
    } finally {
      setHandingOff(false);
    }
  };

  // Khách đổi ý: huỷ gặp nhân viên khi chưa có nhân viên nhận, bot trả lời lại như thường
  const cancelHandoff = async () => {
    if (!userId || handingOff) return;
    setHandingOff(true);
    setError(null);
    try {
      apply(customer ? await api.customerCancelHandoff() : await api.cancelHandoff(userId));
      setAtBottom(true);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Chưa huỷ được, anh/chị thử lại giúp em nhé.");
      refresh();
    } finally {
      setHandingOff(false);
    }
  };

  const refresh = useCallback(async () => {
    if (!userId || sendingRef.current) return;
    try {
      const c = await fetchMessages();
      if (!sendingRef.current) apply(c);
    } catch {
      /* chưa có hội thoại hoặc mất kết nối tạm thời: thử lại ở lần sau */
    } finally {
      setLoaded(true);
    }
  }, [userId, fetchMessages]);

  useEffect(() => {
    refresh();
    const id = setInterval(() => document.visibilityState === "visible" && refresh(), POLL_MS);
    return () => clearInterval(id);
  }, [refresh]);

  // Kênh sự kiện: nhân viên trả lời / tiếp quản là hiện ngay, không chờ lần hỏi lại kế tiếp
  useEffect(() => {
    if (!userId) return;
    return listenConversation(customer ? "customer" : "guest", userId, () => refresh());
  }, [userId, customer, refresh]);

  // Hiện dần câu trả lời vừa nhận (khoảng 1–1,5 giây cho mọi độ dài)
  useEffect(() => {
    if (!typing || typing.n >= typing.len) return;
    const step = Math.max(2, Math.ceil(typing.len / 90));
    const id = setTimeout(() => setTyping((t) => (t ? { ...t, n: Math.min(t.len, t.n + step) } : t)), TYPE_TICK_MS);
    return () => clearTimeout(id);
  }, [typing]);

  const scrollToBottom = (smooth = true) => {
    const el = scrollRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  };

  useEffect(() => {
    if (atBottom) scrollToBottom(!typing);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messages, pending, steps, typing?.n]);

  const onScroll = () => {
    const el = scrollRef.current;
    if (el) setAtBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 80);
  };

  const send = async (text: string) => {
    const ids = uploaded.map((a) => a.id).join(", ");
    const t = text.trim() || (ids ? `Em gửi ảnh / video bằng chứng (${ids})` : "");
    if (!t || !userId || sendingRef.current || uploading) return;
    attachments.forEach((a) => a.preview && URL.revokeObjectURL(a.preview));
    setAttachments([]);
    sendingRef.current = true;
    setInput("");
    setPending(t);
    setSteps([]);
    setTyping(null);
    setError(null);
    setAtBottom(true);
    const onStatus = (s: ChatStatus) =>
      setSteps((prev) => {
        const last = prev.at(-1);
        return last && last.stage === s.stage && last.agent === s.agent ? prev : [...prev, s];
      });
    try {
      const out = customer ? await api.customerChatStream(t, onStatus) : await api.chatStream(userId, t, onStatus);
      const c = await fetchMessages();
      const reply = out.turn_id ? c.messages.find((m) => m.turn_id === out.turn_id) : undefined;
      if (reply) setTyping({ turnId: out.turn_id!, n: 0, len: reply.content.length });
      apply(c);
    } catch (e) {
      setError(
        e instanceof ApiError && e.status === 0
          ? "Mất kết nối, anh/chị thử lại giúp em nhé."
          : e instanceof ApiError && e.status === 429
            ? e.message
            : "Gửi chưa được, anh/chị thử lại giúp em nhé.",
      );
      setInput(t);
    } finally {
      sendingRef.current = false;
      setPending(null);
      setSteps([]);
      inputRef.current?.focus();
    }
  };

  const restart = () => {
    if (!confirm("Bắt đầu cuộc trò chuyện mới? Cuộc trò chuyện hiện tại sẽ không hiện ở đây nữa.")) return;
    const id = newId();
    try {
      localStorage.setItem(STORAGE_KEY, id);
    } catch {}
    setMessages([]);
    setMode("bot");
    setEscalated(false);
    setUserId(id);
  };

  const empty = loaded && messages.length === 0 && !pending;
  const tg = channels?.telegram && channels.telegram_username ? channels.telegram_username : null;

  const fill = (text: string) => {
    setInput(text);
    setTimeout(() => {
      const el = inputRef.current;
      if (el) {
        el.focus();
        el.setSelectionRange(text.length, text.length);
      }
    }, 0);
  };

  const guest = !customer;
  const firstAgent = guest ? "Agent Hướng dẫn" : "Agent Điều phối";
  // Agent đang phụ trách phiên chat (hiển thị ở header)
  const lastAi = [...messages].reverse().find((m) => m.role === "assistant");
  // Đang chờ nhân viên: bấm nút chuyển (bot im lặng) hoặc nhắn "gặp nhân viên" (đã tạo phiếu), chưa có nhân viên nhận
  const waitingStaff = (mode === "staff" && !assignedTo) || (mode === "bot" && escalated);
  const inCharge =
    mode === "staff" && assignedTo
      ? "Nhân viên TechZone"
      : waitingStaff
        ? "Đang chờ nhân viên"
      : pending
        ? firstAgent
        : lastAi
          ? roleOf(agentsOf(lastAi).at(-1)!).label
          : firstAgent;

  return (
    <div className="-mx-4 -my-6 min-h-[calc(100dvh-3rem)] bg-[#F8FAFC] px-4 py-6 sm:-mx-6 sm:px-6 dark:bg-[var(--paper)]">
      <div className="mx-auto grid max-w-[1160px] items-start gap-8 lg:grid-cols-[minmax(0,1fr)_minmax(0,600px)] lg:gap-12">
        {/* ---------- cột trái: tương tác nhanh ---------- */}
        <section className="hidden pt-2 lg:block">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-blue-200 bg-blue-50 px-3 py-1 text-[12px] font-medium text-blue-700 dark:border-blue-500/30 dark:bg-blue-500/10 dark:text-blue-300">
            <Sparkles className="size-3.5" />
            Hệ thống Đa tác vụ AI • Phản hồi &lt; 2 giây
          </span>
          <h1 className="mt-4 text-[30px] font-semibold leading-tight tracking-[-0.02em] text-slate-900 dark:text-slate-100">Hỗ trợ khách hàng TechZone</h1>
          <p className="mt-2 max-w-md text-[14.5px] leading-relaxed text-slate-500">
            Nhiều AI agent chuyên biệt cùng xử lý câu hỏi của anh/chị. Khi cần người thật, nhân viên vào chính cuộc trò chuyện này.
          </p>

          <div className="mt-7 grid gap-3">
            {PROMPT_CARDS.map((c) => (
              <button
                key={c.title}
                onClick={() => fill(guest ? c.guestPrompt : c.prompt)}
                className="group flex items-center gap-4 rounded-xl border border-slate-200/80 bg-white p-4 text-left transition duration-200 hover:-translate-y-px hover:border-blue-500 hover:shadow-sm dark:border-white/10 dark:bg-[#111316]"
              >
                <span className="grid size-10 shrink-0 place-items-center rounded-lg bg-slate-50 text-slate-700 ring-1 ring-slate-200/70 transition group-hover:bg-blue-50 group-hover:text-blue-600 group-hover:ring-blue-200 dark:bg-white/5 dark:text-slate-200 dark:ring-white/10">
                  <c.icon className="size-[18px]" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[14px] font-semibold text-slate-900 dark:text-slate-100">{c.title}</span>
                  <span className="mt-0.5 block text-[12.5px] text-slate-500">{c.desc}</span>
                </span>
                <ChevronRight className="size-4 shrink-0 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-blue-600" />
              </button>
            ))}
          </div>

          {/* Trạng thái đội ngũ AI */}
          <div className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-slate-200/80 bg-white px-4 py-3 dark:border-white/10 dark:bg-[#111316]">
            <span className="text-[12px] font-medium text-slate-500">Đội ngũ AI</span>
            {TEAM.map((a) => (
              <span key={a.key} className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-slate-700 dark:text-slate-200">
                <span className="relative flex size-2">
                  {healthy && <span className="absolute inline-flex size-full animate-ping rounded-full bg-emerald-400 opacity-60" />}
                  <span className={`relative inline-flex size-2 rounded-full ${healthy === false ? "bg-slate-300" : "bg-emerald-500"}`} />
                </span>
                {a.label}
              </span>
            ))}
            {healthy === false && <span className="text-[12px] text-slate-400">Tạm gián đoạn</span>}
          </div>

          {tg && (
            <a href={`https://t.me/${tg}`} target="_blank" rel="noreferrer" className="mt-5 inline-flex items-center gap-2 text-[13px] font-medium text-blue-600 hover:underline">
              <TelegramIcon className="size-3.5" /> Chat qua Telegram @{tg}
            </a>
          )}
        </section>

        {/* ---------- khung chat ---------- */}
        <section className="relative flex h-[calc(100dvh-7.5rem)] min-h-[520px] flex-col overflow-hidden rounded-2xl border border-slate-200/80 bg-white shadow-md shadow-slate-200/50 dark:border-white/10 dark:bg-[#111316] dark:shadow-none">
          <header className="flex shrink-0 items-center gap-3 border-b border-slate-200/70 bg-slate-50/80 px-5 py-3.5 dark:border-white/10 dark:bg-white/[0.03]">
            <span className="relative grid size-9 place-items-center rounded-full bg-slate-900 text-[11px] font-semibold text-white dark:bg-white dark:text-slate-900">
              TZ
              <span className="absolute -bottom-0.5 -right-0.5 size-2.5 rounded-full border-2 border-slate-50 bg-emerald-500 dark:border-[#16181b]" />
            </span>
            <div className="min-w-0 flex-1">
              <div className="text-[14px] font-semibold text-slate-900 dark:text-slate-100">TechZone hỗ trợ</div>
              <div className="flex items-center gap-1.5 text-[12px] text-slate-500">
                <span className={`size-1.5 rounded-full ${waitingStaff ? "bg-orange-400" : pending ? "animate-pulse bg-blue-500" : "bg-emerald-500"}`} />
                {waitingStaff ? (
                  inCharge
                ) : (
                  <>
                    Đang kết nối: <b className="font-medium text-slate-700 dark:text-slate-200">{inCharge}</b>
                    {pending && mode === "bot" && <span className="text-slate-400"> · {steps.at(-1)?.label.toLowerCase() ?? "đang phân tích"}…</span>}
                  </>
                )}
              </div>
            </div>
            {mode === "bot" && !waitingStaff && messages.length > 0 && (
              <button
                onClick={handoff}
                disabled={handingOff || !!pending}
                title="Chuyển cuộc trò chuyện cho nhân viên (8h–21h)"
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-orange-200 bg-orange-50 px-3 text-[12.5px] font-medium text-orange-700 transition hover:bg-orange-100 disabled:opacity-50 dark:border-orange-500/30 dark:bg-orange-500/10 dark:text-orange-200"
              >
                <Headset className="size-3.5" /> {handingOff ? "Đang chuyển…" : "Gặp nhân viên"}
              </button>
            )}
            {customer ? (
              <Link
                href="/account"
                title="Tài khoản của tôi"
                className="inline-flex h-8 max-w-40 items-center truncate rounded-lg border border-slate-200 bg-white px-3 text-[12.5px] font-medium text-slate-700 transition hover:bg-slate-50 dark:border-white/10 dark:bg-transparent dark:text-slate-200"
              >
                {customer.name}
              </Link>
            ) : (
              <button
                onClick={restart}
                title="Trò chuyện mới"
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-[12.5px] font-medium text-slate-700 transition hover:bg-slate-50 dark:border-white/10 dark:bg-transparent dark:text-slate-200"
              >
                <RefreshCw className="size-3.5" /> Mới
              </button>
            )}
          </header>
          {!customer && (
            <div className="flex shrink-0 items-center justify-between gap-3 border-b border-slate-100 px-5 py-2 text-[12.5px] text-slate-500 dark:border-white/5">
              <span>Đăng nhập để tra đơn hàng ngay, không cần nhập số điện thoại.</span>
              <Link href="/account/login?next=/chat" className="shrink-0 font-medium text-blue-600 hover:underline">
                Đăng nhập
              </Link>
            </div>
          )}

          <div ref={scrollRef} onScroll={onScroll} className="scroll-thin min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-5">
            {!loaded &&
              [0, 1, 2].map((i) => <div key={i} className={`h-14 animate-pulse rounded-2xl bg-slate-100 dark:bg-white/5 ${i % 2 ? "ml-24" : "mr-24"}`} />)}

            {empty && (
              <div className="mx-auto mt-6 max-w-sm text-center">
                <span className="mx-auto grid size-11 place-items-center rounded-full bg-blue-50 text-blue-600 ring-1 ring-blue-100 dark:bg-blue-500/10 dark:ring-blue-500/20">
                  <Sparkles className="size-5" />
                </span>
                <div className="mt-3 text-[16px] font-semibold text-slate-900 dark:text-slate-100">Chào anh/chị 👋</div>
                <p className="mt-1 text-[13.5px] leading-relaxed text-slate-500">
                  {guest
                    ? "Em là trợ lý hướng dẫn sử dụng website: đăng ký, đăng nhập, tra cứu đơn hàng, chuyển cho nhân viên, chat qua Telegram. Đăng nhập để được hỗ trợ về đơn hàng, sản phẩm, bảo hành, đổi trả."
                    : "Em có thể giúp tra đơn hàng, tư vấn sản phẩm, hỗ trợ kỹ thuật, đổi trả và giải đáp chính sách."}
                </p>
              </div>
            )}

            {messages.map((m, i) => {
              const last = i === messages.length - 1;
              const rating = m.turn_id ? rated[m.turn_id] : undefined;
              // Nút chuyển nhân viên: bot chưa trả lời được, hoặc khách vừa chấm 👎; chỉ ở tin cuối và khi bot còn đang trả lời
              const offer = last && mode === "bot" && !escalated && m.role === "assistant" && (!!m.suggest_handoff || rating === "down");
              // Thẻ chuyển giao: khi nhóm agent trả lời khác lượt AI trước đó
              const prevAi = messages.slice(0, i).reverse().find((x) => x.role === "assistant");
              const routed =
                m.role === "assistant" && m.agents && m.agents.length > 0 && (!prevAi || agentsOf(prevAi).join() !== agentsOf(m).join());
              return (
                <div key={i} className="space-y-3">
                  {routed && <SystemPill>Đã chuyển tiếp sang {m.agents!.map((a) => roleOf(a).label).join(" & ")}</SystemPill>}
                  <Bubble
                    m={m}
                    rating={rating}
                    onRate={m.turn_id ? (r) => rate(m.turn_id!, r) : undefined}
                    typed={typing && typing.turnId === m.turn_id && typing.n < typing.len ? typing.n : undefined}
                  />
                  {m.role === "assistant" && m.escalated && (
                    <SystemPill tone="orange">
                      Đã chuyển tiếp sang Nhân viên hỗ trợ{m.ticket_id ? <> &amp; tạo phiếu <b className="font-semibold">#{m.ticket_id}</b></> : null}
                    </SystemPill>
                  )}
                  {offer && <HandoffButton busy={handingOff} onClick={handoff} />}
                </div>
              );
            })}
            {pending && (
              <>
                <Bubble m={{ role: "user", content: pending }} />
                {mode === "bot" && <Progress steps={steps} fallback={`${firstAgent} đang soạn trả lời`} />}
              </>
            )}
          </div>

          {!atBottom && (
            <button
              onClick={() => scrollToBottom()}
              className="absolute bottom-[8.5rem] left-1/2 inline-flex h-8 -translate-x-1/2 items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3 text-[12px] font-medium text-slate-600 shadow-sm transition hover:text-blue-600 dark:border-white/10 dark:bg-[#16181b] dark:text-slate-300"
              aria-label="Xuống tin mới nhất"
            >
              <ArrowDown className="size-3.5" /> Tin mới nhất
            </button>
          )}

          <div className="shrink-0 border-t border-slate-100 px-4 pb-4 pt-3 dark:border-white/5">
            {waitingStaff && (
              <div className="mb-2.5 flex items-center gap-3 rounded-xl border border-orange-200/70 bg-orange-50/70 px-3.5 py-2.5 dark:border-orange-500/20 dark:bg-orange-500/10">
                <Headset className="size-4 shrink-0 text-orange-600" />
                <span className="min-w-0 flex-1 text-[12.5px] text-orange-900 dark:text-orange-200">
                  Đang chờ nhân viên vào hỗ trợ (8h–21h). Đổi ý thì anh/chị có thể huỷ để tiếp tục với trợ lý AI.
                </span>
                <button
                  onClick={cancelHandoff}
                  disabled={handingOff}
                  className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-orange-200 bg-white px-3 text-[12.5px] font-medium text-orange-700 transition hover:bg-orange-100 disabled:opacity-50 dark:border-orange-500/30 dark:bg-transparent dark:text-orange-200"
                >
                  <X className="size-3.5" /> {handingOff ? "Đang huỷ…" : "Huỷ gặp nhân viên"}
                </button>
              </div>
            )}
            {mode === "bot" && !pending && (
              <div className="scroll-thin -mx-1 mb-2.5 flex gap-2 overflow-x-auto px-1 pb-0.5">
                {(guest ? GUEST_QUICK_REPLIES : QUICK_REPLIES).map((q) => (
                  <button
                    key={q}
                    onClick={() => send(q)}
                    className="shrink-0 rounded-full border border-slate-200 bg-white px-3 py-1 text-[12.5px] font-medium text-slate-600 transition hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 dark:border-white/10 dark:bg-transparent dark:text-slate-300 dark:hover:bg-blue-500/10"
                  >
                    {q}
                  </button>
                ))}
              </div>
            )}
            {error && (
              <div className="mb-2 rounded-lg bg-rose-50 px-3 py-1.5 text-[12.5px] text-rose-700 dark:bg-rose-500/10 dark:text-rose-300">{error}</div>
            )}
            {attachments.length > 0 && (
              <div className="mb-2 flex flex-wrap gap-2" aria-live="polite">
                {attachments.map((a) => (
                  <div
                    key={a.key}
                    title={a.error ?? a.file.name}
                    className={`relative flex h-14 items-center gap-2 rounded-lg border pl-1 pr-7 text-[12px] ${
                      a.state === "error"
                        ? "border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300"
                        : "border-slate-200 bg-white text-slate-600 dark:border-white/10 dark:bg-white/5 dark:text-slate-300"
                    }`}
                  >
                    {a.preview ? (
                      // eslint-disable-next-line @next/next/no-img-element -- ảnh xem trước cục bộ (blob:)
                      <img src={a.preview} alt="" className="size-12 rounded-md object-cover" />
                    ) : (
                      <span className="grid size-12 place-items-center rounded-md bg-slate-100 text-[11px] font-medium dark:bg-white/10">Video</span>
                    )}
                    <span className="max-w-[140px]">
                      <span className="block truncate font-medium">{a.file.name}</span>
                      <span className="flex items-center gap-1">
                        {a.state === "uploading" && <><Loader2 className="size-3 animate-spin" /> Đang tải lên…</>}
                        {a.state === "done" && <><Check className="size-3 text-emerald-600" /> Đã nhận · {a.id}</>}
                        {a.state === "error" && <span className="truncate">{a.error}</span>}
                      </span>
                    </span>
                    <button
                      type="button"
                      onClick={() => removeAttachment(a.key)}
                      aria-label={`Bỏ ${a.file.name} khỏi tin nhắn`}
                      className="absolute right-1 top-1 rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-white/10"
                    >
                      <X className="size-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                send(input);
              }}
              className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white p-1.5 pl-2 transition focus-within:border-blue-400 focus-within:ring-4 focus-within:ring-blue-500/10 dark:border-white/10 dark:bg-white/[0.03]"
            >
              <input
                ref={fileRef}
                type="file"
                accept={EVIDENCE_TYPES.join(",")}
                multiple
                hidden
                onChange={(e) => pickFiles(e.target.files)}
              />
              <button
                type="button"
                onClick={() => (guest ? setError("Anh/chị đăng nhập để gửi ảnh / video bằng chứng (hoá đơn, sản phẩm lỗi, thùng hàng...).") : fileRef.current?.click())}
                disabled={!userId || !!pending || attachments.length >= MAX_FILES}
                title={guest ? "Đăng nhập để gửi ảnh / video" : `Gửi ảnh / video bằng chứng (ảnh ≤ ${MAX_IMAGE_MB}MB, video ≤ ${MAX_VIDEO_MB}MB / 60 giây)`}
                aria-label="Đính kèm ảnh hoặc video"
                className="grid size-9 shrink-0 place-items-center rounded-lg text-slate-500 transition hover:bg-slate-100 hover:text-slate-700 disabled:opacity-40 dark:hover:bg-white/10"
              >
                <Paperclip className="size-4" />
              </button>
              <input
                ref={inputRef}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder="Nhập tin nhắn…"
                maxLength={2000}
                disabled={!userId}
                className="min-w-0 flex-1 bg-transparent text-[14px] text-slate-800 outline-none placeholder:text-slate-400 dark:text-slate-100"
              />
              <button
                type="submit"
                disabled={!!pending || uploading || (!input.trim() && !uploaded.length)}
                aria-label="Gửi"
                className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg bg-blue-600 px-4 text-[13.5px] font-medium text-white transition hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-blue-600/50"
              >
                <Send className="size-4" /> Gửi
              </button>
            </form>
            {tg && (
              <a
                href={`https://t.me/${tg}`}
                target="_blank"
                rel="noreferrer"
                className="mt-2 flex items-center justify-center gap-1.5 text-[12px] text-slate-500 hover:text-blue-600 lg:hidden"
              >
                <TelegramIcon className="size-3.5" /> Chat qua Telegram @{tg}
              </a>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}

// Thông báo hệ thống nằm giữa luồng chat: agent chuyển giao, tạo phiếu
function SystemPill({ children, tone = "slate" }: { children: React.ReactNode; tone?: "slate" | "orange" }) {
  return (
    <div className="flex justify-center">
      <span
        className={`inline-flex max-w-[90%] items-center gap-1.5 rounded-lg px-3 py-1.5 text-[12px] ${
          tone === "orange"
            ? "bg-orange-50 text-orange-800 ring-1 ring-orange-200/60 dark:bg-orange-500/10 dark:text-orange-200 dark:ring-orange-500/20"
            : "bg-slate-100/80 text-slate-600 ring-1 ring-slate-200/60 dark:bg-white/5 dark:text-slate-300 dark:ring-white/10"
        }`}
      >
        <CornerDownRight className="size-3.5 shrink-0" />
        <span>{children}</span>
      </span>
    </div>
  );
}

function HandoffButton({ busy, onClick }: { busy: boolean; onClick: () => void }) {
  return (
    <div className="ml-11 flex flex-wrap items-center gap-3 rounded-xl border border-slate-200/80 bg-white px-4 py-3 shadow-[0_1px_3px_rgba(0,0,0,0.04)] dark:border-white/10 dark:bg-white/[0.03]">
      <span className="grid size-8 place-items-center rounded-full bg-orange-50 text-orange-600 ring-1 ring-orange-100">
        <Headset className="size-4" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="text-[13px] font-medium text-slate-800 dark:text-slate-100">Câu trả lời chưa giúp được anh/chị?</div>
        <div className="text-[12px] text-slate-500">Nhân viên trả lời ngay trong khung chat này (8h–21h)</div>
      </div>
      <button
        onClick={onClick}
        disabled={busy}
        className="inline-flex h-8 items-center rounded-lg bg-blue-600 px-3 text-[12.5px] font-medium text-white transition hover:bg-blue-700 disabled:opacity-50"
      >
        {busy ? "Đang chuyển…" : "Chuyển cho nhân viên"}
      </button>
    </div>
  );
}

// Tiến độ của lượt đang xử lý: các bước đã xong (dấu tích) và bước đang chạy (chấm nhảy)
function Progress({ steps, fallback }: { steps: ChatStatus[]; fallback: string }) {
  const shown = steps.filter((s) => s.stage !== "received");
  const current = shown.at(-1);
  const done = shown.slice(0, -1).slice(-3);
  return (
    <div className="flex items-start gap-2.5" aria-live="polite">
      <BotAvatar />
      <div className="min-w-0 rounded-2xl rounded-tl-md bg-slate-100 px-4 py-2.5 text-[13px] text-slate-500 dark:bg-white/[0.06]">
        {done.map((s, i) => (
          <div key={i} className="mb-1 flex items-center gap-2 text-[12.5px] text-slate-400">
            <Check className="size-3.5 shrink-0 text-emerald-500" />
            <span className="truncate">{s.label}</span>
          </div>
        ))}
        <div className="flex items-center gap-2">
          <span className="flex shrink-0 gap-1">
            {[0, 150, 300].map((d) => (
              <span key={d} className="size-1.5 animate-bounce rounded-full bg-slate-400" style={{ animationDelay: `${d}ms` }} />
            ))}
          </span>
          <span className="text-slate-600 dark:text-slate-300">{current?.label ?? fallback}…</span>
        </div>
      </div>
    </div>
  );
}

function BotAvatar() {
  return (
    <span className="grid size-8 shrink-0 place-items-center rounded-full bg-slate-900 text-[10px] font-semibold text-white dark:bg-white dark:text-slate-900">TZ</span>
  );
}

function Bubble({
  m,
  rating,
  onRate,
  typed,
}: {
  m: Message;
  rating?: "up" | "down";
  onRate?: (r: "up" | "down") => void;
  typed?: number; // đang hiện dần: số ký tự đã hiện
}) {
  if (m.role === "user") {
    return (
      <div className="flex flex-col items-end">
        <div className="max-w-[80%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-blue-600 px-4 py-2.5 text-[14px] leading-relaxed text-white">
          {m.content}
        </div>
        {m.ts && <span className="mt-1 pr-1 text-[11px] tabular-nums text-slate-400">{fmtClock(m.ts)}</span>}
      </div>
    );
  }
  const staff = m.role === "staff";
  return (
    <div className="flex gap-2.5">
      {staff ? (
        <span className="grid size-8 shrink-0 place-items-center rounded-full bg-emerald-100 text-[10px] font-semibold text-emerald-700">NV</span>
      ) : (
        <BotAvatar />
      )}
      <div className="min-w-0 max-w-[85%]">
        <div className="mb-1 flex flex-wrap items-center gap-1.5">
          <span className="text-[12.5px] font-semibold text-slate-800 dark:text-slate-100">{staff ? m.staff_name || "Nhân viên" : "TechZone"}</span>
          {staff ? (
            <span className="rounded-full bg-emerald-50 px-2 py-px text-[11px] font-medium text-emerald-700 ring-1 ring-emerald-200/70">Nhân viên hỗ trợ</span>
          ) : m.kind ? (
            <span
              className={`rounded-full px-2 py-px text-[11px] font-medium ring-1 ${
                m.kind === "notification" ? "bg-amber-50 text-amber-700 ring-amber-200/70" : "bg-emerald-50 text-emerald-700 ring-emerald-200/70"
              }`}
            >
              {m.kind === "notification" ? "Thông báo chủ động" : "Cập nhật yêu cầu"}
            </span>
          ) : (
            agentsOf(m).map((a) => (
              <span key={a} className={`rounded-full px-2 py-px text-[11px] font-medium ring-1 ${roleOf(a).tone}`}>
                {roleOf(a).label}
              </span>
            ))
          )}
          {m.ts && <span className="text-[11px] tabular-nums text-slate-400">{fmtClock(m.ts)}</span>}
        </div>
        <div
          className={`whitespace-pre-wrap break-words rounded-2xl rounded-tl-md px-4 py-2.5 text-[14px] leading-relaxed ${
            staff
              ? "bg-emerald-50/70 text-slate-800 ring-1 ring-emerald-100 dark:bg-emerald-500/10 dark:text-slate-100 dark:ring-emerald-500/20"
              : "bg-slate-100 text-slate-800 dark:bg-white/[0.06] dark:text-slate-100"
          }`}
        >
          {typed === undefined ? (
            m.content
          ) : (
            <>
              {m.content.slice(0, typed)}
              <span className="ml-px inline-block h-[1.05em] w-[2px] translate-y-[2px] animate-pulse bg-blue-500" aria-hidden />
            </>
          )}
        </div>
        {onRate && typed === undefined && (
          <div className="mt-1.5 flex items-center gap-1 text-[12px] text-slate-400">
            {(["up", "down"] as const).map((r) => {
              const Icon = r === "up" ? ThumbsUp : ThumbsDown;
              return (
                <button
                  key={r}
                  onClick={() => onRate(r)}
                  disabled={!!rating}
                  aria-label={r === "up" ? "Câu trả lời hữu ích" : "Câu trả lời chưa ổn"}
                  className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 transition ${
                    rating === r ? "bg-blue-50 text-blue-600" : rating ? "hidden" : "hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-white/5"
                  }`}
                >
                  <Icon className="size-3.5" />
                </button>
              );
            })}
            {rating && <span className="ml-1">Cảm ơn anh/chị!</span>}
          </div>
        )}
      </div>
    </div>
  );
}
