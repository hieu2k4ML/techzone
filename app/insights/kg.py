"""Knowledge Graph quan hệ khách hàng ─ đơn hàng ─ sản phẩm ─ khiếu nại ─ giao dịch ─ hội thoại.

Đỉnh (id dạng "<loại>:<mã>"):
  customer:C00001   order:DH10001   product:<sku>   complaint:TK00001 | complaint:CS00001
  transaction:PAY-DH10001 (thanh toán) | transaction:RF00001 (hoàn tiền) | transaction:AR00001 (thao tác có tiền)
  conversation:web_xxx | tg_xxx | cus_xxx
Cạnh (có hướng, có nhãn):
  customer ─PLACED→ order ─CONTAINS→ product          customer ─FILED→ complaint ─ABOUT→ order / product
  transaction ─PAYS / REFUNDS→ order                  customer ─CHATTED→ conversation ─ESCALATED_TO→ complaint
  complaint ─SETTLED_BY→ transaction (hoàn tiền / thao tác sinh ra từ phiếu, ca)

Đồ thị dựng lại từ dữ liệu nghiệp vụ mỗi lần đọc (ảnh chụp có đệm), nên luôn khớp với nguồn và không phải đồng bộ hai nơi.
Khi dữ liệu lớn, có thể ghi ra bảng cạnh (edges) trong PostgreSQL hoặc dùng Apache AGE; API giữ nguyên.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field

from app.insights.snapshot import Snapshot

NODE_TYPES = ("customer", "order", "product", "complaint", "transaction", "conversation")


@dataclass
class Graph:
    nodes: dict[str, dict] = field(default_factory=dict)
    edges: list[dict] = field(default_factory=list)
    adj: dict[str, list[int]] = field(default_factory=lambda: defaultdict(list))

    def node(self, nid: str, type_: str, label: str, **attrs) -> str:
        if nid not in self.nodes:
            self.nodes[nid] = {"id": nid, "type": type_, "label": label, **attrs}
        else:
            self.nodes[nid].update({k: v for k, v in attrs.items() if v is not None})
        return nid

    def edge(self, src: str, dst: str, rel: str, **attrs) -> None:
        if src not in self.nodes or dst not in self.nodes or src == dst:
            return
        i = len(self.edges)
        self.edges.append({"source": src, "target": dst, "rel": rel, **attrs})
        self.adj[src].append(i)
        self.adj[dst].append(i)

    def neighbors(self, nid: str) -> list[tuple[str, dict]]:
        out = []
        for i in self.adj.get(nid, []):
            e = self.edges[i]
            out.append((e["target"] if e["source"] == nid else e["source"], e))
        return out


def _complaint_kind(t: dict) -> str:
    return {"exchange": "Đổi hàng", "warranty": "Bảo hành", "tech_support": "Kỹ thuật", "human_handoff": "Chuyển nhân viên"}.get(t.get("type"), t.get("type") or "Phiếu")


def build(snap: Snapshot) -> Graph:
    g = Graph()
    for cid, c in snap.customers.items():
        g.node(f"customer:{cid}", "customer", c.get("name") or cid, customer_id=cid, since=str(c.get("created_at") or "")[:10])

    for o in snap.orders:
        oid, cid = o["order_id"], o.get("customer_id")
        if cid and f"customer:{cid}" not in g.nodes:
            g.node(f"customer:{cid}", "customer", cid, customer_id=cid)
        g.node(f"order:{oid}", "order", oid, status=o.get("status"), total=o.get("total") or 0, created_at=str(o.get("created_at") or "")[:10],
               carrier=o.get("carrier"))
        g.edge(f"customer:{cid}", f"order:{oid}", "PLACED")
        for it in o.get("items") or []:
            sku = it.get("sku")
            if not sku:
                continue
            p = snap.products.get(sku) or {}
            g.node(f"product:{sku}", "product", p.get("name") or it.get("name") or sku, sku=sku, category=p.get("category") or it.get("category"),
                   brand=p.get("brand"), price=p.get("price") or it.get("unit_price"))
            g.edge(f"order:{oid}", f"product:{sku}", "CONTAINS", qty=it.get("qty", 1), amount=(it.get("unit_price") or 0) * (it.get("qty") or 1))
        if o.get("status") != "cancelled" and o.get("total"):
            tx = f"transaction:PAY-{oid}"
            g.node(tx, "transaction", f"Thanh toán {oid}", kind="payment", amount=o.get("total"), method=o.get("payment_method"),
                   created_at=str(o.get("created_at") or "")[:10])
            g.edge(tx, f"order:{oid}", "PAYS")

    # khiếu nại: phiếu hỗ trợ + ca xử lý tự động (bỏ ca bị thay thế)
    for t in snap.tickets:
        nid = g.node(f"complaint:{t['ticket_id']}", "complaint", f"{t['ticket_id']} · {_complaint_kind(t)}", kind=t.get("type"),
                     status=t.get("status"), reason=t.get("reason"), created_at=str(t.get("created_at") or "")[:16],
                     sentiment=(t.get("router") or {}).get("sentiment"))
        cid = t.get("customer_id")
        if cid:
            g.edge(f"customer:{cid}", nid, "FILED")
        if t.get("order_id"):
            g.edge(nid, f"order:{t['order_id']}", "ABOUT")
        for sku in [t.get("product_sku")] + list(t.get("skus") or []):
            if sku:
                g.edge(nid, f"product:{sku}", "ABOUT")
        if t.get("channel_user_id"):
            conv = _conversation(g, snap, t["channel_user_id"])
            g.edge(conv, nid, "ESCALATED_TO")
    for c in snap.cases:
        if c.get("outcome") == "superseded":
            continue
        nid = g.node(f"complaint:{c['case_id']}", "complaint", f"{c['case_id']} · Ca {c.get('type') or ''}".strip(), kind=f"case:{c.get('type')}",
                     status=c.get("status"), reason=(c.get("tags") or {}).get("reason"), created_at=str(c.get("created_at") or "")[:16])
        if c.get("customer_id"):
            g.edge(f"customer:{c['customer_id']}", nid, "FILED")
        if c.get("order_id"):
            g.edge(nid, f"order:{c['order_id']}", "ABOUT")
        for sku in (c.get("tags") or {}).get("skus") or []:
            g.edge(nid, f"product:{sku}", "ABOUT")
        if c.get("user_id"):
            g.edge(_conversation(g, snap, c["user_id"]), nid, "ESCALATED_TO")

    # giao dịch hoàn tiền / thao tác có tiền
    for r in snap.refunds:
        nid = g.node(f"transaction:{r['request_id']}", "transaction", f"Hoàn tiền {r['request_id']}", kind="refund", amount=r.get("amount") or 0,
                     status=r.get("status"), reason=r.get("reason"), created_at=str(r.get("created_at") or "")[:10])
        if r.get("order_id"):
            g.edge(nid, f"order:{r['order_id']}", "REFUNDS")
        for src in (r.get("ticket_id"), r.get("case_id")):
            if src:
                g.edge(f"complaint:{src}", nid, "SETTLED_BY")
    for a in snap.actions:
        amount = (a.get("facts") or {}).get("amount")
        if not amount:
            continue
        links = a.get("links") or {}
        if links.get("refund_request_id") and f"transaction:{links['refund_request_id']}" in g.nodes:
            continue  # hoàn tiền đã có đỉnh riêng (refund_requests)
        nid = g.node(f"transaction:{a['action_id']}", "transaction", f"{a.get('title') or a.get('action')} {a['action_id']}",
                     kind=a.get("action"), amount=amount, status=a.get("status"), created_at=str(a.get("created_at") or "")[:10])
        oid = (a.get("params") or {}).get("order_id") or (a.get("facts") or {}).get("order_id")
        if oid:
            g.edge(nid, f"order:{oid}", "REFUNDS" if "refund" in (a.get("action") or "") else "AFFECTS")
        if links.get("case_id"):
            g.edge(f"complaint:{links['case_id']}", nid, "SETTLED_BY")

    # hội thoại của khách đã biết (kể cả không có phiếu)
    for uid in snap.conversations:
        if snap.customer_of_user(uid):
            _conversation(g, snap, uid)
    _annotate(g, snap)
    return g


def _conversation(g: Graph, snap: Snapshot, user_id: str) -> str:
    nid = f"conversation:{user_id}"
    conv = snap.conversations.get(user_id) or {}
    channel = conv.get("channel") or ("telegram" if user_id.startswith("tg_") else "web")
    g.node(nid, "conversation", f"Chat {channel} {user_id[-6:]}", channel=channel, messages=conv.get("message_count"),
           escalated=conv.get("escalated"))
    cid = snap.customer_of_user(user_id)
    if cid and f"customer:{cid}" in g.nodes:
        if not any(e["rel"] == "CHATTED" and nid in (e["source"], e["target"]) for _, e in g.neighbors(nid)):
            g.edge(f"customer:{cid}", nid, "CHATTED")
    return nid


def _annotate(g: Graph, snap: Snapshot) -> None:
    """Chỉ số tổng hợp gắn vào đỉnh: số đơn / doanh thu / khiếu nại của khách; số đơn / khiếu nại / tỉ lệ lỗi của sản phẩm."""
    for nid, n in g.nodes.items():
        nb = g.neighbors(nid)
        if n["type"] == "customer":
            orders = [g.nodes[x] for x, e in nb if e["rel"] == "PLACED"]
            n["orders"] = len(orders)
            n["revenue"] = sum(o.get("total") or 0 for o in orders if o.get("status") != "cancelled")
            n["complaints"] = sum(1 for _, e in nb if e["rel"] == "FILED")
        elif n["type"] == "product":
            orders = {x for x, e in nb if e["rel"] == "CONTAINS"}
            complaints = {x for x, e in nb if e["rel"] == "ABOUT"}
            # khiếu nại gắn với đơn chứa sản phẩm cũng tính (phiếu thường chỉ ghi mã đơn)
            for o in orders:
                complaints |= {x for x, e in g.neighbors(o) if e["rel"] == "ABOUT" and g.nodes[x]["type"] == "complaint"}
            n["orders"] = len(orders)
            n["complaints"] = len(complaints)
            n["complaint_rate"] = round(len(complaints) / len(orders), 3) if orders else None


def subgraph(g: Graph, focus: str, depth: int = 2, limit: int = 160) -> dict:
    """Đỉnh trong bán kính `depth` quanh `focus` (BFS), tối đa `limit` đỉnh; đỉnh gần được giữ trước."""
    if focus not in g.nodes:
        return {"focus": focus, "nodes": [], "edges": [], "truncated": False}
    dist = {focus: 0}
    q = deque([focus])
    truncated = False
    while q:
        cur = q.popleft()
        if dist[cur] >= depth:
            continue
        for nb, _ in g.neighbors(cur):
            if nb not in dist:
                if len(dist) >= limit:
                    truncated = True
                    break
                dist[nb] = dist[cur] + 1
                q.append(nb)
    keep = set(dist)
    edges = [e for e in g.edges if e["source"] in keep and e["target"] in keep]
    nodes = [{**g.nodes[n], "depth": d, "degree": len(g.adj.get(n, []))} for n, d in dist.items()]
    return {"focus": focus, "nodes": nodes, "edges": edges, "truncated": truncated}


def overview(g: Graph, top: int = 8) -> dict:
    """Thống kê toàn đồ thị + các quan hệ đáng chú ý cho nhân viên."""
    types = Counter(n["type"] for n in g.nodes.values())
    rels = Counter(e["rel"] for e in g.edges)
    products = [n for n in g.nodes.values() if n["type"] == "product" and n.get("orders")]
    risky = sorted((p for p in products if p.get("complaints")), key=lambda p: (-(p["complaint_rate"] or 0), -p["complaints"]))[:top]
    customers = sorted((n for n in g.nodes.values() if n["type"] == "customer"), key=lambda c: (-c.get("complaints", 0), -c.get("revenue", 0)))
    # cặp sản phẩm cùng bị khiếu nại bởi một khách: gợi ý lỗi tương thích / lô hàng chung
    pairs: Counter = Counter()
    for c in customers:
        prods = set()
        for comp, e in g.neighbors(c["id"]):
            if e["rel"] != "FILED":
                continue
            for x, e2 in g.neighbors(comp):
                if e2["rel"] == "ABOUT":
                    prods |= {x} if g.nodes[x]["type"] == "product" else {p for p, e3 in g.neighbors(x) if e3["rel"] == "CONTAINS"}
        for a in prods:
            for b in prods:
                if a < b:
                    pairs[(a, b)] += 1
    return {
        "nodes": len(g.nodes), "edges": len(g.edges),
        "node_types": {t: types.get(t, 0) for t in NODE_TYPES},
        "relations": dict(rels.most_common()),
        "risky_products": [{"id": p["id"], "label": p["label"], "orders": p["orders"], "complaints": p["complaints"],
                            "complaint_rate": p["complaint_rate"]} for p in risky],
        "top_customers": [{"id": c["id"], "label": c["label"], "orders": c.get("orders", 0), "revenue": c.get("revenue", 0),
                           "complaints": c.get("complaints", 0)} for c in customers[:top]],
        "co_complained_products": [{"a": g.nodes[a]["label"], "b": g.nodes[b]["label"], "customers": n}
                                   for (a, b), n in pairs.most_common(top) if n >= 2],
    }


def search(g: Graph, q: str, limit: int = 12) -> list[dict]:
    q = q.strip().lower()
    if not q:
        return []
    hits = [n for n in g.nodes.values() if q in n["id"].lower() or q in str(n.get("label", "")).lower()]
    hits.sort(key=lambda n: (NODE_TYPES.index(n["type"]), -len(g.adj.get(n["id"], []))))
    return [{"id": n["id"], "type": n["type"], "label": n["label"], "degree": len(g.adj.get(n["id"], []))} for n in hits[:limit]]


def default_focus(g: Graph) -> str | None:
    """Đỉnh mặc định khi mở tab: khách có nhiều quan hệ nhất."""
    cands = [n for n in g.nodes.values() if n["type"] == "customer"] or list(g.nodes.values())
    return max(cands, key=lambda n: len(g.adj.get(n["id"], [])))["id"] if cands else None
