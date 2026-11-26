"use client";

import { useId } from "react";

// Ảnh minh hoạ sản phẩm vẽ bằng SVG (dùng khi sản phẩm chưa có ảnh thật). Dạng thiết bị suy từ danh mục + tên;
// màu vỏ và hình nền màn hình chọn cố định theo SKU để mỗi sản phẩm một vẻ nhưng không đổi giữa các lần tải.
// Không vẽ logo / kiểu dáng độc quyền của hãng: chỉ là thiết bị chung chung.

export type Shape =
  | "phone" | "laptop" | "tablet" | "earbuds" | "headphones" | "speaker" | "watch" | "band"
  | "charger" | "powerbank" | "mouse" | "case" | "software" | "giftcard";

export function shapeOf(category: string, name = ""): Shape {
  const n = name.toLowerCase();
  switch (category) {
    case "phone": return "phone";
    case "laptop": return "laptop";
    case "tablet": return "tablet";
    case "audio": return /airpods|buds|true wireless/.test(n) ? "earbuds" : /loa|speaker|flip|charge/.test(n) ? "speaker" : "headphones";
    case "watch": return /band|vòng/.test(n) ? "band" : "watch";
    case "software": return "software";
    case "gift_card": return "giftcard";
    default:
      if (/pin dự phòng|power ?bank|mah/.test(n)) return "powerbank";
      if (/chuột|mouse/.test(n)) return "mouse";
      if (/ốp|case|bao da/.test(n)) return "case";
      return "charger";
  }
}

const FINISHES = [
  { body: ["#3a3f47", "#16191e"], edge: "#4b515b", light: false }, // đen
  { body: ["#f1f3f5", "#cfd4da"], edge: "#b9c0c8", light: true }, // bạc
  { body: ["#cfdcf0", "#93abcf"], edge: "#8aa1c4", light: true }, // xanh
  { body: ["#e6dccf", "#bfae98"], edge: "#ad9c86", light: true }, // titan sa mạc
  { body: ["#d5e2d3", "#9fb79c"], edge: "#93ab90", light: true }, // xanh lá nhạt
  { body: ["#e8d3de", "#c49cb0"], edge: "#b88fa4", light: true }, // hồng
];
const WALLPAPERS = [
  ["#6366f1", "#ec4899"],
  ["#0ea5e9", "#6366f1"],
  ["#f59e0b", "#ef4444"],
  ["#10b981", "#0ea5e9"],
  ["#8b5cf6", "#06b6d4"],
];
const BACKDROPS: Record<Shape, [string, string]> = {
  phone: ["#eef2ff", "#e0e7ff"], laptop: ["#f1f5f9", "#e2e8f0"], tablet: ["#f5f3ff", "#ede9fe"],
  earbuds: ["#fff7ed", "#ffedd5"], headphones: ["#fffbeb", "#fef3c7"], speaker: ["#ecfeff", "#cffafe"],
  watch: ["#ecfdf5", "#d1fae5"], band: ["#f0fdf4", "#dcfce7"], charger: ["#f0f9ff", "#e0f2fe"],
  powerbank: ["#f0f9ff", "#e0f2fe"], mouse: ["#f8fafc", "#e2e8f0"], case: ["#fdf2f8", "#fce7f3"],
  software: ["#eff6ff", "#dbeafe"], giftcard: ["#fff1f2", "#ffe4e6"],
};

function hash(s: string) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return h >>> 0;
}

export function DeviceArt({ sku, category, name, className = "" }: { sku: string; category: string; name?: string; className?: string }) {
  const uid = useId().replace(/:/g, "");
  const shape = shapeOf(category, name);
  const h = hash(sku);
  const f = FINISHES[h % FINISHES.length];
  const wp = WALLPAPERS[(h >>> 4) % WALLPAPERS.length];
  const [bg1, bg2] = BACKDROPS[shape];
  const id = (k: string) => `${uid}-${k}`;
  const body = `url(#${id("body")})`;
  const screen = `url(#${id("screen")})`;

  return (
    <svg viewBox="0 0 400 300" className={className} role="img" aria-label={name ?? "Sản phẩm"} preserveAspectRatio="xMidYMid meet">
      <defs>
        <linearGradient id={id("bg")} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor={bg1} />
          <stop offset="1" stopColor={bg2} />
        </linearGradient>
        <linearGradient id={id("body")} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor={f.body[0]} />
          <stop offset="1" stopColor={f.body[1]} />
        </linearGradient>
        <linearGradient id={id("screen")} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor={wp[0]} />
          <stop offset="1" stopColor={wp[1]} />
        </linearGradient>
        <radialGradient id={id("glow")} cx="0.3" cy="0.2" r="0.9">
          <stop offset="0" stopColor="#fff" stopOpacity="0.35" />
          <stop offset="0.6" stopColor="#fff" stopOpacity="0" />
        </radialGradient>
        <filter id={id("shadow")} x="-20%" y="-20%" width="140%" height="150%">
          <feDropShadow dx="0" dy="10" stdDeviation="10" floodColor="#0f172a" floodOpacity="0.18" />
        </filter>
      </defs>
      <rect width="400" height="300" fill={`url(#${id("bg")})`} />
      <circle cx="320" cy="60" r="90" fill="#fff" opacity="0.35" />
      <ellipse cx="200" cy="262" rx="120" ry="10" fill="#0f172a" opacity="0.08" />
      <g filter={`url(#${id("shadow")})`}>
        <Shape shape={shape} body={body} screen={screen} edge={f.edge} light={f.light} glow={`url(#${id("glow")})`} accent={wp[0]} />
      </g>
    </svg>
  );
}

function Shape({ shape, body, screen, edge, light, glow, accent }: { shape: Shape; body: string; screen: string; edge: string; light: boolean; glow: string; accent: string }) {
  const ink = light ? "#0f172a" : "#ffffff";
  switch (shape) {
    case "phone":
      return (
        <>
          {/* mặt lưng (phía sau, hơi nghiêng) */}
          <g transform="rotate(10 250 150)">
            <rect x="200" y="42" width="96" height="200" rx="20" fill={body} stroke={edge} strokeWidth="2" />
            <rect x="212" y="54" width="44" height="46" rx="12" fill="#0f172a" opacity="0.12" />
            <circle cx="225" cy="67" r="8" fill="#1e293b" stroke={edge} strokeWidth="2" />
            <circle cx="243" cy="86" r="8" fill="#1e293b" stroke={edge} strokeWidth="2" />
            <circle cx="244" cy="66" r="3" fill="#fef3c7" opacity="0.9" />
          </g>
          {/* mặt trước */}
          <rect x="118" y="40" width="100" height="210" rx="22" fill="#0b0d10" stroke={edge} strokeWidth="3" />
          <rect x="124" y="46" width="88" height="198" rx="17" fill={screen} />
          <rect x="124" y="46" width="88" height="198" rx="17" fill={glow} />
          <rect x="152" y="54" width="32" height="9" rx="4.5" fill="#0b0d10" />
          <text x="168" y="100" textAnchor="middle" fontSize="22" fontWeight="600" fill="#fff" fontFamily="system-ui">10:09</text>
          <rect x="216" y="92" width="4" height="26" rx="2" fill={edge} />
        </>
      );
    case "laptop":
      return (
        <>
          <rect x="88" y="48" width="224" height="150" rx="10" fill={body} stroke={edge} strokeWidth="2" />
          <rect x="96" y="56" width="208" height="134" rx="4" fill="#0b0d10" />
          <rect x="100" y="60" width="200" height="126" rx="2" fill={screen} />
          <rect x="100" y="60" width="200" height="126" rx="2" fill={glow} />
          <rect x="116" y="76" width="70" height="8" rx="4" fill="#fff" opacity="0.55" />
          <rect x="116" y="92" width="110" height="6" rx="3" fill="#fff" opacity="0.3" />
          <path d="M60 200 H340 L354 216 Q354 222 346 222 H54 Q46 222 46 216 Z" fill={body} stroke={edge} strokeWidth="2" />
          <rect x="176" y="200" width="48" height="6" rx="3" fill="#0f172a" opacity="0.15" />
        </>
      );
    case "tablet":
      return (
        <>
          <rect x="82" y="52" width="236" height="170" rx="18" fill={body} stroke={edge} strokeWidth="3" />
          <rect x="94" y="64" width="212" height="146" rx="8" fill={screen} />
          <rect x="94" y="64" width="212" height="146" rx="8" fill={glow} />
          {[0, 1, 2, 3].map((i) => (
            <rect key={i} x={112 + i * 46} y="150" width="30" height="30" rx="8" fill="#fff" opacity="0.35" />
          ))}
          <text x="200" y="120" textAnchor="middle" fontSize="26" fontWeight="600" fill="#fff" fontFamily="system-ui">10:09</text>
          <g transform="rotate(-28 300 220)">
            <rect x="240" y="232" width="130" height="9" rx="4.5" fill="#f8fafc" stroke="#cbd5e1" strokeWidth="1.5" />
            <path d="M370 232 L384 236.5 L370 241 Z" fill="#94a3b8" />
          </g>
        </>
      );
    case "earbuds":
      return (
        <>
          <rect x="140" y="128" width="120" height="96" rx="38" fill="#fafafa" stroke="#d4d4d8" strokeWidth="2" />
          <path d="M142 160 H258" stroke="#d4d4d8" strokeWidth="2" />
          <circle cx="200" cy="190" r="3" fill={accent} />
          {[
            { x: 150, r: -14 },
            { x: 250, r: 14 },
          ].map((b) => (
            <g key={b.x} transform={`rotate(${b.r} ${b.x} 80)`}>
              <ellipse cx={b.x} cy="72" rx="20" ry="18" fill="#fafafa" stroke="#d4d4d8" strokeWidth="2" />
              <ellipse cx={b.x + (b.r < 0 ? 10 : -10)} cy="70" rx="7" ry="8" fill="#334155" opacity="0.8" />
              <rect x={b.x - 6} y="80" width="12" height="44" rx="6" fill="#fafafa" stroke="#d4d4d8" strokeWidth="2" />
            </g>
          ))}
        </>
      );
    case "headphones":
      return (
        <>
          <path d="M110 170 C110 70 290 70 290 170" fill="none" stroke={body} strokeWidth="22" strokeLinecap="round" />
          <path d="M110 170 C110 70 290 70 290 170" fill="none" stroke={edge} strokeWidth="2" strokeLinecap="round" opacity="0.6" />
          {[108, 292].map((x) => (
            <g key={x}>
              <rect x={x - 32} y="150" width="64" height="92" rx="30" fill={body} stroke={edge} strokeWidth="2" />
              <rect x={x - 22} y="162" width="44" height="68" rx="22" fill="#0f172a" opacity="0.18" />
            </g>
          ))}
          <circle cx="292" cy="230" r="3" fill={accent} />
        </>
      );
    case "speaker":
      return (
        <>
          <rect x="96" y="104" width="208" height="100" rx="50" fill={body} stroke={edge} strokeWidth="2" />
          {Array.from({ length: 9 }).map((_, i) => (
            <path key={i} d={`M${130 + i * 18} 112 V196`} stroke={ink} strokeOpacity="0.08" strokeWidth="6" />
          ))}
          <ellipse cx="104" cy="154" rx="14" ry="46" fill={accent} opacity="0.85" />
          <ellipse cx="296" cy="154" rx="14" ry="46" fill={accent} opacity="0.85" />
          <rect x="176" y="146" width="48" height="16" rx="8" fill={ink} opacity="0.75" />
          <rect x="80" y="196" width="240" height="6" rx="3" fill="#0f172a" opacity="0.06" />
        </>
      );
    case "watch":
      return (
        <>
          <rect x="168" y="18" width="64" height="264" rx="22" fill={body} stroke={edge} strokeWidth="2" />
          <rect x="138" y="88" width="124" height="134" rx="34" fill="#16191e" stroke={edge} strokeWidth="4" />
          <rect x="148" y="98" width="104" height="114" rx="26" fill="#000" />
          <circle cx="200" cy="155" r="38" fill="none" stroke="#ef4444" strokeWidth="7" strokeDasharray="180 240" strokeLinecap="round" transform="rotate(-90 200 155)" />
          <circle cx="200" cy="155" r="27" fill="none" stroke="#22c55e" strokeWidth="7" strokeDasharray="120 200" strokeLinecap="round" transform="rotate(-90 200 155)" />
          <circle cx="200" cy="155" r="16" fill="none" stroke="#06b6d4" strokeWidth="7" strokeDasharray="70 120" strokeLinecap="round" transform="rotate(-90 200 155)" />
          <rect x="262" y="128" width="8" height="26" rx="4" fill={edge} />
        </>
      );
    case "band":
      return (
        <>
          <path d="M120 70 C70 150 70 160 120 240" fill="none" stroke={body} strokeWidth="34" strokeLinecap="round" />
          <path d="M280 70 C330 150 330 160 280 240" fill="none" stroke={body} strokeWidth="34" strokeLinecap="round" />
          <path d="M120 70 Q200 40 280 70" fill="none" stroke={body} strokeWidth="34" strokeLinecap="round" />
          <rect x="150" y="190" width="100" height="56" rx="28" fill="#0b0d10" stroke={edge} strokeWidth="3" />
          <rect x="160" y="198" width="80" height="40" rx="20" fill={screen} />
          <text x="200" y="224" textAnchor="middle" fontSize="16" fontWeight="600" fill="#fff" fontFamily="system-ui">10:09</text>
        </>
      );
    case "charger":
      return (
        <>
          <rect x="182" y="62" width="9" height="34" rx="3" fill="#94a3b8" />
          <rect x="209" y="62" width="9" height="34" rx="3" fill="#94a3b8" />
          <rect x="140" y="92" width="120" height="132" rx="22" fill={body} stroke={edge} strokeWidth="2" />
          <rect x="140" y="92" width="120" height="132" rx="22" fill={glow} />
          {[140, 168, 196].map((y) => (
            <rect key={y} x="186" y={y} width="28" height="10" rx="5" fill="#0f172a" opacity="0.7" />
          ))}
          <circle cx="200" cy="118" r="3" fill={accent} />
        </>
      );
    case "powerbank":
      return (
        <>
          <rect x="112" y="86" width="176" height="128" rx="24" fill={body} stroke={edge} strokeWidth="2" />
          <rect x="112" y="86" width="176" height="128" rx="24" fill={glow} />
          {[0, 1, 2, 3].map((i) => (
            <circle key={i} cx={176 + i * 16} cy="186" r="4" fill={i < 3 ? accent : ink} opacity={i < 3 ? 1 : 0.2} />
          ))}
          <rect x="182" y="210" width="36" height="8" rx="4" fill="#0f172a" opacity="0.6" />
        </>
      );
    case "mouse":
      return (
        <>
          <path d="M200 52 C268 52 290 120 286 176 C282 236 246 258 200 258 C154 258 118 236 114 176 C110 120 132 52 200 52 Z" fill={body} stroke={edge} strokeWidth="2" />
          <path d="M200 52 C268 52 290 120 286 176 C282 236 246 258 200 258 C154 258 118 236 114 176 C110 120 132 52 200 52 Z" fill={glow} />
          <path d="M200 56 V130" stroke={ink} strokeOpacity="0.15" strokeWidth="2" />
          <rect x="192" y="78" width="16" height="34" rx="8" fill="#0f172a" opacity="0.7" />
          <path d="M128 168 C120 180 120 200 130 210" fill="none" stroke={accent} strokeWidth="6" strokeLinecap="round" />
        </>
      );
    case "case":
      return (
        <>
          <rect x="140" y="36" width="120" height="232" rx="28" fill={body} stroke={edge} strokeWidth="3" />
          <rect x="140" y="36" width="120" height="232" rx="28" fill={glow} />
          <rect x="154" y="50" width="54" height="56" rx="16" fill="#0f172a" opacity="0.18" />
          <circle cx="170" cy="66" r="9" fill="none" stroke="#0f172a" strokeOpacity="0.35" strokeWidth="3" />
          <circle cx="192" cy="90" r="9" fill="none" stroke="#0f172a" strokeOpacity="0.35" strokeWidth="3" />
          <rect x="258" y="96" width="6" height="34" rx="3" fill={edge} />
        </>
      );
    case "software":
      return (
        <>
          <path d="M130 70 L270 70 L290 90 L290 240 L150 240 L130 220 Z" fill="#fff" stroke="#cbd5e1" strokeWidth="2" />
          <path d="M270 70 L290 90 L150 90 L130 70 Z" fill="#e2e8f0" />
          <rect x="160" y="112" width="100" height="80" rx="10" fill={screen} />
          {[0, 1].map((r) =>
            [0, 1].map((c) => <rect key={`${r}${c}`} x={178 + c * 34} y={126 + r * 30} width="26" height="22" rx="5" fill="#fff" opacity="0.75" />),
          )}
          <rect x="160" y="208" width="70" height="8" rx="4" fill="#94a3b8" />
        </>
      );
    case "giftcard":
      return (
        <g transform="rotate(-8 200 150)">
          <rect x="90" y="80" width="220" height="140" rx="16" fill={screen} />
          <rect x="90" y="80" width="220" height="140" rx="16" fill={glow} />
          <rect x="110" y="104" width="34" height="26" rx="5" fill="#fde68a" />
          <text x="112" y="196" fontSize="26" fontWeight="700" fill="#fff" fontFamily="system-ui">TZ</text>
          <text x="290" y="196" textAnchor="end" fontSize="16" fontWeight="600" fill="#fff" opacity="0.9" fontFamily="system-ui">GIFT CARD</text>
          <path d="M250 80 V220" stroke="#fff" strokeOpacity="0.5" strokeWidth="10" />
        </g>
      );
  }
}
