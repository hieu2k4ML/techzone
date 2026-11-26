// Bộ icon SVG nhỏ (nét 1.8, theo màu chữ hiện tại)
type P = { className?: string };
const base = (className = "size-5") => ({
  className,
  fill: "none",
  viewBox: "0 0 24 24",
  stroke: "currentColor",
  strokeWidth: 1.8,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  "aria-hidden": true,
});

export const SendIcon = ({ className }: P) => (
  <svg {...base(className)}><path d="M5 12 3.5 4.5 20.5 12 3.5 19.5 5 12Zm0 0h7" /></svg>
);
export const SparkIcon = ({ className }: P) => (
  <svg {...base(className)}><path d="M12 3v3m0 12v3M3 12h3m12 0h3M6.3 6.3l2.1 2.1m7.2 7.2 2.1 2.1m0-11.4-2.1 2.1m-7.2 7.2-2.1 2.1" /></svg>
);
export const ChatIcon = ({ className }: P) => (
  <svg {...base(className)}><path d="M7.5 18.5 4 20l1-3.6A8 8 0 1 1 7.5 18.5Z" /><path d="M8.5 11h.01M12 11h.01M15.5 11h.01" /></svg>
);
export const TicketIcon = ({ className }: P) => (
  <svg {...base(className)}><path d="M4 7a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v2a2 2 0 0 0 0 4v2a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-2a2 2 0 0 0 0-4V7Z" /><path d="M14 5v12" strokeDasharray="2 2" /></svg>
);
export const MoneyIcon = ({ className }: P) => (
  <svg {...base(className)}><rect x="3" y="6" width="18" height="12" rx="2" /><circle cx="12" cy="12" r="2.5" /><path d="M6.5 9.5h.01M17.5 14.5h.01" /></svg>
);
export const InboxIcon = ({ className }: P) => (
  <svg {...base(className)}><path d="M4 13 6.5 5h11L20 13v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-5Z" /><path d="M4 13h4.5l1 2h5l1-2H20" /></svg>
);
export const RefreshIcon = ({ className }: P) => (
  <svg {...base(className)}><path d="M20 11a8 8 0 0 0-14.5-4.6L4 8m0-4v4h4M4 13a8 8 0 0 0 14.5 4.6L20 16m0 4v-4h-4" /></svg>
);
export const CloseIcon = ({ className }: P) => (
  <svg {...base(className)}><path d="m6 6 12 12M18 6 6 18" /></svg>
);
export const CheckIcon = ({ className }: P) => (
  <svg {...base(className)}><path d="m5 12.5 4.5 4.5L19 7.5" /></svg>
);
export const AlertIcon = ({ className }: P) => (
  <svg {...base(className)}><path d="M12 8v5m0 3.5h.01" /><path d="M10.3 3.9 2.6 17.5A2 2 0 0 0 4.3 20.5h15.4a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z" /></svg>
);
export const PlusIcon = ({ className }: P) => (
  <svg {...base(className)}><path d="M12 5v14M5 12h14" /></svg>
);
export const UserIcon = ({ className }: P) => (
  <svg {...base(className)}><circle cx="12" cy="8" r="3.5" /><path d="M5 20a7 7 0 0 1 14 0" /></svg>
);
export const TelegramIcon = ({ className }: P) => (
  <svg className={className ?? "size-5"} viewBox="0 0 24 24" fill="currentColor" aria-hidden>
    <path d="M21.4 4.3 18.3 19.1c-.2 1-.8 1.3-1.7.8l-4.6-3.4-2.2 2.1c-.2.2-.5.5-1 .5l.3-4.7 8.6-7.8c.4-.3-.1-.5-.6-.2L6.5 13.1 2 11.7c-1-.3-1-1 .2-1.5l17.8-6.9c.8-.3 1.6.2 1.4 1Z" />
  </svg>
);
export const ArrowDownIcon = ({ className }: P) => (
  <svg {...base(className)}><path d="M12 5v14m0 0-6-6m6 6 6-6" /></svg>
);
