"use client";

import { useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/Badge";
import { Empty, Segmented, Toolbar } from "@/components/ops/common";
import { useToast } from "@/components/ui";
import { api, ApiError, vnd } from "@/lib/api";
import type { GraphHit, GraphNode, GraphOut, NodeType } from "@/lib/insights";
import { NODE_META, pct, REL_VI, shortVnd } from "@/lib/insights";

// Knowledge Graph: đỉnh trọng tâm ở giữa, đỉnh cách 1 bước ở vòng trong, 2 bước ở vòng ngoài (đỉnh con xếp gần đỉnh cha).
// Bấm một đỉnh để lấy nó làm trọng tâm. Mỗi đỉnh có chữ cái loại + nhãn (không phân biệt bằng màu đơn thuần); có dạng bảng.

const W = 760;
const H = 540;
const CX = W / 2;
const CY = H / 2;

type Pos = { x: number; y: number; a: number };

function layout(g: GraphOut): Map<string, Pos> {
  const pos = new Map<string, Pos>();
  if (!g.focus) return pos;
  pos.set(g.focus, { x: CX, y: CY, a: 0 });
  const nb = new Map<string, string[]>();
  for (const e of g.edges) {
    nb.set(e.source, [...(nb.get(e.source) ?? []), e.target]);
    nb.set(e.target, [...(nb.get(e.target) ?? []), e.source]);
  }
  const maxDepth = Math.max(0, ...g.nodes.map((n) => n.depth));
  const ringR = (d: number) => (Math.min(W, H) / 2 - 46) * (d / Math.max(1, maxDepth));
  for (let d = 1; d <= maxDepth; d++) {
    const ring = g.nodes.filter((n) => n.depth === d);
    // góc mong muốn = trung bình góc các đỉnh cha (vòng trong); vòng 1 sắp theo loại cho gọn
    const want = ring.map((n) => {
      const parents = (nb.get(n.id) ?? []).map((p) => pos.get(p)).filter((p): p is Pos => !!p && p !== pos.get(g.focus!));
      const a = parents.length ? Math.atan2(parents.reduce((s, p) => s + Math.sin(p.a), 0), parents.reduce((s, p) => s + Math.cos(p.a), 0)) : 0;
      return { n, a: d === 1 ? Object.keys(NODE_META).indexOf(n.type) : a };
    });
    want.sort((p, q) => p.a - q.a || p.n.id.localeCompare(q.n.id));
    const start = d === 1 ? -Math.PI / 2 : (want[0]?.a ?? 0) - Math.PI / Math.max(2, want.length);
    want.forEach(({ n }, i) => {
      const a = start + (i / want.length) * Math.PI * 2;
      pos.set(n.id, { x: CX + ringR(d) * Math.cos(a), y: CY + ringR(d) * Math.sin(a) * 0.86, a });
    });
  }
  return pos;
}

function detail(n: GraphNode): string[] {
  const out: string[] = [];
  if (n.type === "customer") out.push(`${n.orders ?? 0} đơn · ${vnd(n.revenue ?? 0)}`, `${n.complaints ?? 0} khiếu nại`);
  if (n.type === "order") out.push(`${n.status ?? ""} · ${vnd(n.total ?? 0)}`, String(n.created_at ?? ""));
  if (n.type === "product") out.push(`${n.orders ?? 0} đơn · ${n.complaints ?? 0} khiếu nại`, `Tỉ lệ khiếu nại ${pct(n.complaint_rate)}`);
  if (n.type === "complaint") out.push(`${n.status ?? ""}${n.reason ? " · " + n.reason : ""}`, String(n.created_at ?? ""));
  if (n.type === "transaction") out.push(`${n.kind ?? ""} · ${vnd(n.amount ?? 0)}`, String(n.status ?? n.created_at ?? ""));
  if (n.type === "conversation") out.push(`${n.channel ?? ""} · ${n.messages ?? 0} tin`, n.escalated ? "Đã chuyển nhân viên" : "");
  return out.filter(Boolean);
}

export function KnowledgeGraphPanel() {
  const toast = useToast();
  const [data, setData] = useState<GraphOut | null | undefined>(undefined);
  const [focus, setFocus] = useState<string | null>(null);
  const [depth, setDepth] = useState<"1" | "2" | "3">("2");
  const [hover, setHover] = useState<string | null>(null);
  const [view, setView] = useState<"graph" | "table">("graph");
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<GraphHit[]>([]);

  useEffect(() => {
    api.graph(focus, Number(depth)).then(setData).catch((e) => {
      toast(e instanceof ApiError ? e.message : "Không tải được đồ thị", "error");
      setData(null);
    });
  }, [focus, depth, toast]);

  useEffect(() => {
    if (q.trim().length < 2) {
      setHits([]);
      return;
    }
    const t = setTimeout(() => api.graphSearch(q.trim()).then(setHits).catch(() => setHits([])), 250);
    return () => clearTimeout(t);
  }, [q]);

  const pos = useMemo(() => (data ? layout(data) : new Map<string, Pos>()), [data]);
  const byId = useMemo(() => new Map((data?.nodes ?? []).map((n) => [n.id, n])), [data]);
  const linked = useMemo(() => {
    if (!hover || !data) return null;
    const s = new Set([hover]);
    data.edges.forEach((e) => (e.source === hover ? s.add(e.target) : e.target === hover ? s.add(e.source) : null));
    return s;
  }, [hover, data]);
  const showAllLabels = (data?.nodes.length ?? 0) <= 40;
  const focusNode = data?.focus ? byId.get(data.focus) : undefined;
  const ov = data?.overview;

  return (
    <div>
      <Toolbar title="Knowledge Graph" hint="Quan hệ khách hàng ─ đơn hàng ─ sản phẩm ─ khiếu nại ─ giao dịch ─ hội thoại. Bấm một đỉnh để xem quanh nó">
        <div className="relative">
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Tìm khách, mã đơn, sản phẩm…" className="field !h-7 !w-56 !text-[12.5px]" aria-label="Tìm đỉnh" />
          {hits.length > 0 && (
            <ul className="card absolute right-0 z-20 mt-1 max-h-72 w-72 overflow-auto p-1 shadow-lg">
              {hits.map((h) => (
                <li key={h.id}>
                  <button onClick={() => { setFocus(h.id); setQ(""); setHits([]); }} className="flex w-full items-center gap-2 rounded-[4px] px-2 py-1.5 text-left text-[12.5px] hover:bg-[var(--hover)]">
                    <TypeDot type={h.type} />
                    <span className="min-w-0 flex-1 truncate">{h.label}</span>
                    <span className="num text-[11px] text-muted">{h.degree}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <Segmented value={depth} onChange={setDepth} options={[{ key: "1", label: "1 bước" }, { key: "2", label: "2 bước" }, { key: "3", label: "3 bước" }]} />
        <Segmented value={view} onChange={setView} options={[{ key: "graph", label: "Đồ thị" }, { key: "table", label: "Bảng" }]} />
      </Toolbar>

      {data === undefined ? (
        <div className="p-4"><div className="skeleton h-[420px]" /></div>
      ) : !data || !data.focus ? (
        <Empty>Chưa có dữ liệu để dựng đồ thị (cần khách hàng, đơn hàng hoặc phiếu hỗ trợ).</Empty>
      ) : (
        <div className="grid gap-0 xl:grid-cols-[minmax(0,1fr)_300px]">
          <div className="min-w-0 border-b border-rule p-3 xl:border-b-0 xl:border-r">
            <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] text-muted" role="list" aria-label="Chú thích">
              {(Object.keys(NODE_META) as NodeType[]).map((t) => (
                <span key={t} role="listitem" className="flex items-center gap-1.5">
                  <TypeDot type={t} /> {NODE_META[t].label} <span className="num">{ov?.node_types[t] ?? 0}</span>
                </span>
              ))}
              {data.truncated && <Badge tone="amber">Đã rút gọn: chỉ hiện {data.nodes.length} đỉnh gần nhất</Badge>}
            </div>
            {view === "graph" ? (
              <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" role="img" aria-label={`Đồ thị quanh ${focusNode?.label ?? ""}`}>
                {data.edges.map((e, i) => {
                  const a = pos.get(e.source);
                  const b = pos.get(e.target);
                  if (!a || !b) return null;
                  const on = linked ? linked.has(e.source) && linked.has(e.target) : true;
                  return (
                    <g key={i} opacity={on ? 1 : 0.15}>
                      <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="var(--rule-strong)" strokeWidth={1} />
                      {linked && on && (
                        <text x={(a.x + b.x) / 2} y={(a.y + b.y) / 2 - 3} fontSize={9.5} textAnchor="middle" fill="var(--muted)">{REL_VI[e.rel] ?? e.rel}</text>
                      )}
                    </g>
                  );
                })}
                {data.nodes.map((n) => {
                  const p = pos.get(n.id);
                  if (!p) return null;
                  const r = n.depth === 0 ? 17 : n.depth === 1 ? 12 : 9;
                  const on = linked ? linked.has(n.id) : true;
                  const label = showAllLabels || n.depth <= 1 || hover === n.id;
                  return (
                    <g key={n.id} opacity={on ? 1 : 0.25} className="cursor-pointer" onMouseEnter={() => setHover(n.id)} onMouseLeave={() => setHover(null)}
                      onClick={() => n.id !== data.focus && setFocus(n.id)} role="button" aria-label={`${NODE_META[n.type].label} ${n.label}`}>
                      <circle cx={p.x} cy={p.y} r={r + 6} fill="transparent" />
                      <circle cx={p.x} cy={p.y} r={r} fill={NODE_META[n.type].color} stroke="var(--surface)" strokeWidth={2} />
                      <text x={p.x} y={p.y + (n.depth === 0 ? 4.5 : 3.5)} fontSize={n.depth === 0 ? 12 : 9.5} fontWeight={600} textAnchor="middle" fill="#fff">
                        {NODE_META[n.type].letter}
                      </text>
                      {label && (
                        <text x={p.x} y={p.y + r + 12} fontSize={n.depth === 0 ? 12 : 10} fontWeight={n.depth === 0 ? 600 : 400} textAnchor="middle" fill="var(--ink)"
                          stroke="var(--surface)" strokeWidth={3} paintOrder="stroke">
                          {n.label.length > 24 ? n.label.slice(0, 23) + "…" : n.label}
                        </text>
                      )}
                    </g>
                  );
                })}
              </svg>
            ) : (
              <div className="scroll-thin max-h-[540px] overflow-auto">
                <table className="w-full text-[12.5px]">
                  <thead>
                    <tr className="panel border-b border-rule text-left text-[11.5px] text-muted">
                      {["Đỉnh", "Loại", "Cách trọng tâm", "Thông tin", "Số quan hệ"].map((h) => <th key={h} className="px-2.5 py-1.5 font-medium">{h}</th>)}
                    </tr>
                  </thead>
                  <tbody>
                    {[...data.nodes].sort((a, b) => a.depth - b.depth).map((n) => (
                      <tr key={n.id} className="cursor-pointer border-b border-rule last:border-0 hover:bg-[var(--hover)]" onClick={() => setFocus(n.id)}>
                        <td className="px-2.5 py-1.5 font-medium">{n.label}</td>
                        <td className="px-2.5 py-1.5"><span className="flex items-center gap-1.5"><TypeDot type={n.type} />{NODE_META[n.type].label}</span></td>
                        <td className="num px-2.5 py-1.5">{n.depth}</td>
                        <td className="px-2.5 py-1.5 text-muted">{detail(n).join(" · ")}</td>
                        <td className="num px-2.5 py-1.5">{n.degree}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <aside className="space-y-4 p-3.5 text-[12.5px]">
            {(hover ? byId.get(hover) : focusNode) && (() => {
              const n = (hover ? byId.get(hover) : focusNode)!;
              return (
                <div>
                  <div className="text-[11.5px] text-muted">{hover ? "Đang trỏ" : "Trọng tâm"}</div>
                  <div className="mt-0.5 flex items-center gap-2 text-[13.5px] font-semibold"><TypeDot type={n.type} />{n.label}</div>
                  <div className="num mt-0.5 text-[11.5px] text-muted">{n.id}</div>
                  <ul className="mt-1 space-y-0.5">{detail(n).map((d) => <li key={d}>{d}</li>)}</ul>
                </div>
              );
            })()}
            {ov && ov.risky_products.length > 0 && (
              <Section title="Sản phẩm bị khiếu nại nhiều (theo tỉ lệ)">
                {ov.risky_products.slice(0, 5).map((p) => (
                  <Row key={p.id} onClick={() => setFocus(p.id)} left={p.label} right={`${pct(p.complaint_rate)} · ${p.complaints}/${p.orders}`} />
                ))}
              </Section>
            )}
            {ov && ov.top_customers.length > 0 && (
              <Section title="Khách có nhiều quan hệ / khiếu nại">
                {ov.top_customers.slice(0, 5).map((c) => (
                  <Row key={c.id} onClick={() => setFocus(c.id)} left={c.label} right={`${c.complaints} KN · ${shortVnd(c.revenue)}`} />
                ))}
              </Section>
            )}
            {ov && ov.co_complained_products.length > 0 && (
              <Section title="Cặp sản phẩm cùng bị một khách khiếu nại">
                {ov.co_complained_products.map((p) => <Row key={p.a + p.b} left={`${p.a} + ${p.b}`} right={`${p.customers} khách`} />)}
              </Section>
            )}
            {ov && (
              <div className="text-[11.5px] text-muted">
                Toàn đồ thị: <span className="num">{ov.nodes}</span> đỉnh, <span className="num">{ov.edges}</span> quan hệ
              </div>
            )}
          </aside>
        </div>
      )}
    </div>
  );
}

function TypeDot({ type }: { type: NodeType }) {
  return (
    <span className="inline-flex size-4 shrink-0 items-center justify-center rounded-full text-[9px] font-semibold text-white" style={{ background: NODE_META[type].color }} aria-hidden>
      {NODE_META[type].letter}
    </span>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="mb-1 text-[11.5px] font-medium text-muted">{title}</div>
      <div className="space-y-px">{children}</div>
    </div>
  );
}

function Row({ left, right, onClick }: { left: string; right: string; onClick?: () => void }) {
  return (
    <button onClick={onClick} disabled={!onClick} className="flex w-full items-center gap-2 rounded-[4px] px-1.5 py-1 text-left hover:bg-[var(--hover)] disabled:hover:bg-transparent">
      <span className="min-w-0 flex-1 truncate">{left}</span>
      <span className="num shrink-0 text-[11.5px] text-muted">{right}</span>
    </button>
  );
}
