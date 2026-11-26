"""Phân tích khách hàng (app/insights): Knowledge Graph, hành trình ý định, CLV + dự báo + ưu tiên, gom cụm khiếu nại, dự đoán hài lòng.
Dùng ảnh chụp dữ liệu tổng hợp nên kết quả xác định, không phụ thuộc kho dùng chung của phiên test."""
from __future__ import annotations

import itertools
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.insights import complaints, journey, kg, satisfaction, value
from app.insights.snapshot import Snapshot

NOW = datetime(2026, 11, 24, 9, 0)
TZ = timezone(timedelta(hours=7))
_ids = itertools.count(1)
PRODUCTS = {
    "PH-1": {"sku": "PH-1", "name": "Điện thoại X1", "category": "phone", "brand": "A", "price": 20_000_000},
    "AC-1": {"sku": "AC-1", "name": "Sạc nhanh 65W", "category": "accessory", "brand": "B", "price": 800_000},
    "LP-1": {"sku": "LP-1", "name": "Laptop Z", "category": "laptop", "brand": "C", "price": 30_000_000},
}


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat(timespec="seconds")


def order(cid, days_ago, sku="PH-1", status="delivered"):
    p = PRODUCTS[sku]
    return {"order_id": f"DH{next(_ids):05d}", "customer_id": cid, "status": status, "created_at": iso(days_ago),
            "items": [{"sku": sku, "name": p["name"], "qty": 1, "unit_price": p["price"]}], "total": p["price"], "payment_method": "COD",
            "carrier": "GHN"}


def turn(user, minutes_ago, intents, sentiment="neutral", question="", **kw):
    ts = (NOW - timedelta(minutes=minutes_ago)).replace(tzinfo=TZ)
    return {"turn_id": f"t{next(_ids)}", "user_id": user, "channel": "web", "intents": intents, "sentiment": sentiment, "question": question,
            "created_at": ts, "escalated": False, "answered": True, "failed": False, "latency_ms": 2000, "agents": [], **kw}


def snap(**kw) -> Snapshot:
    base = dict(now=NOW, customers={}, orders=[], tickets=[], refunds=[], actions=[], cases=[], alerts=[], turns=[], feedback={},
                conversations={}, products=PRODUCTS)
    base.update(kw)
    base["turns"] = sorted(base["turns"], key=lambda t: t["created_at"])
    return Snapshot(**base)


def customers(*ids):
    return {c: {"customer_id": c, "name": f"Khách {c}", "created_at": iso(400)} for c in ids}


# ------------------------------------------------------------------ Knowledge Graph
def test_knowledge_graph_links_entities_and_finds_risky_product():
    o1, o2, o3 = order("C1", 30), order("C2", 20), order("C2", 10, sku="AC-1")
    tickets = [{"ticket_id": "TK1", "type": "exchange", "customer_id": "C1", "order_id": o1["order_id"], "status": "open", "created_at": iso(5),
                "channel_user_id": "cus_C1"},
               {"ticket_id": "TK2", "type": "warranty", "customer_id": "C2", "order_id": o2["order_id"], "status": "open", "created_at": iso(3)}]
    refunds = [{"request_id": "RF1", "order_id": o1["order_id"], "customer_id": "C1", "amount": 20_000_000, "status": "pending_human_review",
                "created_at": iso(4), "ticket_id": "TK1"}]
    s = snap(customers=customers("C1", "C2"), orders=[o1, o2, o3], tickets=tickets, refunds=refunds,
             conversations={"cus_C1": {"user_id": "cus_C1", "customer_id": "C1", "channel": "web", "message_count": 4}})
    g = kg.build(s)
    rels = {(e["source"], e["rel"], e["target"]) for e in g.edges}
    assert ("customer:C1", "PLACED", f"order:{o1['order_id']}") in rels
    assert (f"order:{o1['order_id']}", "CONTAINS", "product:PH-1") in rels
    assert ("customer:C1", "FILED", "complaint:TK1") in rels
    assert ("transaction:RF1", "REFUNDS", f"order:{o1['order_id']}") in rels
    assert ("complaint:TK1", "SETTLED_BY", "transaction:RF1") in rels
    assert ("conversation:cus_C1", "ESCALATED_TO", "complaint:TK1") in rels
    # sản phẩm: 2 đơn, cả 2 bị khiếu nại (phiếu chỉ ghi mã đơn) -> tỉ lệ 100%; sạc không bị khiếu nại
    assert g.nodes["product:PH-1"]["complaint_rate"] == 1.0
    ov = kg.overview(g)
    assert ov["risky_products"][0]["id"] == "product:PH-1"
    assert all(p["id"] != "product:AC-1" for p in ov["risky_products"])
    sub = kg.subgraph(g, "customer:C1", depth=1)
    assert {n["id"] for n in sub["nodes"]} >= {"customer:C1", f"order:{o1['order_id']}", "complaint:TK1"}
    assert "product:PH-1" not in {n["id"] for n in sub["nodes"]}  # cách 2 bước
    assert kg.search(g, "TK1")[0]["id"] == "complaint:TK1"


# ------------------------------------------------------------------ hành trình ý định
def test_journey_detects_escalation_and_sessions():
    turns = [turn("u1", 60, ["order_status"], "neutral", "đơn của tôi đâu"),
             turn("u1", 50, ["chitchat"], "neutral", "ok"),
             turn("u1", 40, ["complaint"], "negative", "giao trễ quá"),
             turn("u1", 30, ["refund", "complaint"], "angry", "tôi muốn hoàn tiền")]
    j = journey.analyze_conversation(turns)
    assert j["path"] == ["order_status", "complaint", "refund"]
    assert j["shifts"][0]["kind"] == "escalation" and j["shifts"][0]["from"] == "order_status"
    assert j["timeline"][1]["primary"] == "order_status"  # chitchat giữ ý định trước
    assert j["status"] == "escalating" and j["sentiment_trend"] < 0

    calm = [turn("u2", 3000, ["complaint"], "negative", "máy lỗi"),
            turn("u2", 30, ["product_info"], "neutral", "giá laptop"),   # phiên khác (cách > 6 giờ)
            turn("u2", 20, ["chitchat"], "positive", "cảm ơn")]
    j2 = journey.analyze_conversation(calm)
    assert j2["sessions"] == 2 and j2["shifts"] == []  # đổi chủ đề giữa hai lần liên hệ không tính

    ov = journey.overview(snap(turns=turns + calm))
    assert ov["status"]["escalating"] == 1
    assert {"from": "order_status", "to": "complaint", "count": 1, "kind": "escalation"} in ov["transitions"]
    assert ov["conversations_list"][0]["user_id"] == "u1"  # đang leo thang lên đầu
    esc = {r["intent"]: r for r in ov["escalation_by_start"]}
    assert esc["order_status"]["rate"] == 1.0


# ------------------------------------------------------------------ CLV / phân khúc / dự báo / ưu tiên
def test_clv_rewards_repeat_recent_buyers_and_flags_risk():
    orders = [order("LOYAL", d) for d in (300, 200, 100, 10)] + [order("ONCE", 330, sku="AC-1")] + [order("RISK", d) for d in (120, 20)]
    tickets = [{"ticket_id": "TKR", "type": "human_handoff", "customer_id": "RISK", "status": "open", "created_at": iso(1)}]
    refunds = [{"request_id": "RFR", "customer_id": "RISK", "status": "rejected", "amount": 1, "created_at": iso(2)}]
    vals = value.customer_values(snap(customers=customers("LOYAL", "ONCE", "RISK", "NEW"), orders=orders, tickets=tickets, refunds=refunds))
    assert vals["LOYAL"]["clv"] > vals["RISK"]["clv"] > vals["ONCE"]["clv"]
    assert vals["LOYAL"]["predicted_value"] > 0 and vals["LOYAL"]["segment"] in ("vip", "loyal")
    assert vals["ONCE"]["segment"] == "dormant"          # 1 đơn rẻ cách đây gần 1 năm
    assert vals["RISK"]["segment"] == "at_risk"          # khiếu nại mở + bị từ chối hoàn tiền
    assert vals["NEW"]["segment"] == "prospect" and vals["NEW"]["clv"] == 0
    assert vals["LOYAL"]["rfm"]["f"] >= vals["ONCE"]["rfm"]["f"]


def test_holt_forecast_follows_trend():
    up = value.holt([1, 2, 3, 4, 5, 6, 7, 8], horizon=3)
    assert up["forecast"][0] > 8 and up["forecast"][2] > up["forecast"][0] and up["trend"] > 0
    flat = value.holt([5] * 8, horizon=2)
    assert flat["forecast"] == [5.0, 5.0] and flat["rmse"] == 0
    f = value.forecast(snap(orders=[order("C1", d) for d in (1, 2, 8, 15)]), weeks=4, horizon=2)
    assert len(f["metrics"]["orders"]["actual"]) == 4 and len(f["future_weeks"]) == 2
    assert sum(f["metrics"]["orders"]["actual"]) == 4


def test_priority_queue_ranks_angry_valuable_overdue_first():
    orders = [order("VIP", d, sku="LP-1") for d in (200, 120, 60, 5)] + [order("NEW", 3, sku="AC-1")]
    tickets = [{"ticket_id": "TK-VIP", "type": "human_handoff", "reason": "customer_requested", "customer_id": "VIP", "status": "open",
                "created_at": iso(0.5), "channel_user_id": "cus_VIP"},
               {"ticket_id": "TK-NEW", "type": "tech_support", "customer_id": "NEW", "status": "open", "created_at": (NOW - timedelta(minutes=5)).isoformat()}]
    turns = [turn("cus_VIP", 800, ["order_status"], "neutral"), turn("cus_VIP", 760, ["complaint"], "angry")]
    s = snap(customers=customers("VIP", "NEW"), orders=orders, tickets=tickets, turns=turns,
             conversations={"cus_VIP": {"user_id": "cus_VIP", "customer_id": "VIP"}})
    q = value.priority_queue(s)
    assert [i["id"] for i in q["items"]] == ["TK-VIP", "TK-NEW"]
    top = q["items"][0]
    assert top["tier"] == "P1" and top["sla_breached"] and top["sentiment"] == "angry"
    assert "Chờ lâu so với SLA" in top["reasons"]
    assert 0 < top["satisfaction"]["probability"] < 1
    assert top["satisfaction"]["if_delayed_24h"] < top["satisfaction"]["probability"]


# ------------------------------------------------------------------ gom cụm khiếu nại
def test_complaint_clusters_group_similar_text_and_detect_rising():
    charger = ["Sạc không vào điện, cắm sạc không vào pin", "sac khong vao dien luon shop oi", "cắm sạc không vào, pin không tăng",
               "Sạc không vào được nữa", "điện thoại sạc không vào điện"]
    late = ["Giao hàng trễ quá 5 ngày rồi", "đơn giao hàng trễ hẹn", "giao hàng trễ, chưa thấy shipper"]
    turns = [turn("c%d" % i, 60 * 24 * 2 + i, ["tech_support"], question=q) for i, q in enumerate(charger)]       # 2 ngày trước: gần đây
    turns += [turn("l%d" % i, 60 * 24 * (12 + i), ["complaint"], question=q) for i, q in enumerate(late)]          # 12-14 ngày trước: kỳ nền
    turns += [turn("l9", 60 * 24 * 3, ["complaint"], question="giao hàng trễ lần nữa")]
    turns += [turn("x", 60, ["product_info"], question="giá điện thoại X1 bao nhiêu")]                            # không phải khiếu nại
    r = complaints.analyze(snap(turns=turns), days=30)
    assert r["documents"] == len(charger) + len(late) + 1
    by_size = sorted(r["clusters"], key=lambda c: -c["size"])
    top = by_size[0]
    assert top["size"] == len(charger) and top["status"] == "new"
    assert any("sạc" in t or "không vào" in t for t in top["label"])
    late_c = next(c for c in r["clusters"] if c["size"] == len(late) + 1)
    assert late_c["baseline"] == 3 and late_c["recent"] == 1 and late_c["status"] == "stable"
    assert any("không vào" in t["term"] or "sạc" in t["term"] for t in r["emerging_terms"])


def test_tokenizer_ignores_accents():
    a, _ = complaints.tokenize("Sạc không vào")
    b, _ = complaints.tokenize("sac khong vao")
    assert set(a) == set(b)


# ------------------------------------------------------------------ dự đoán hài lòng
def test_satisfaction_uses_prior_without_feedback():
    m = satisfaction.model(snap())
    assert m.n == 0 and m.summary()["mode"] == "prior"
    good = satisfaction.features(answered=True, sentiment="positive")
    bad = satisfaction.features(answered=False, failed=True, sentiment="angry", problem=True, wait_hours=48, refund_rejected=True)
    assert m.predict(good) > 0.8 > 0.2 > m.predict(bad)
    assert m.explain(bad)[0]["effect"] < 0


def test_satisfaction_learns_from_real_feedback():
    turns, fb = [], {}
    for i in range(40):
        long_wait = i % 2 == 0
        # dữ liệu: câu trả lời chậm (>20s) luôn bị 👎, nhanh luôn 👍 (giả định ban đầu chỉ coi độ trễ là yếu tố nhẹ)
        t = turn(f"s{i}", 10 + i, ["policy_faq"], latency_ms=28_000 if long_wait else 1_000)
        turns.append(t)
        fb[t["turn_id"]] = {"turn_id": t["turn_id"], "rating": "down" if long_wait else "up", "created_at": t["created_at"]}
    s = snap(turns=turns, feedback=fb)
    m = satisfaction.model(s)
    assert m.n == 40 and m.sources == {"feedback": 40}
    assert m.w["latency"] < satisfaction.PRIOR["latency"] - 0.5
    slow = satisfaction.features(answered=True, latency_ms=28_000)
    fast = satisfaction.features(answered=True, latency_ms=1_000)
    assert m.predict(fast) - m.predict(slow) > 0.3
    ev = m.evaluation
    assert ev and ev["samples"] == 40 and ev["brier"] < ev["brier_baseline"]
    ov = satisfaction.overview(s)
    assert ov["csat_actual"] == 0.5 and sum(b["n"] for b in ov["calibration"]) == 40


# ------------------------------------------------------------------ API
def test_insights_endpoints_respond():
    from app.main import app
    client = TestClient(app)
    for path in ("/admin/insights/graph", "/admin/insights/journeys", "/admin/insights/value", "/admin/insights/forecast",
                 "/admin/insights/priority", "/admin/insights/complaints", "/admin/insights/satisfaction"):
        r = client.get(path, params={"fresh": "true"})
        assert r.status_code == 200, (path, r.text[:300])
    assert client.get("/admin/insights/graph", params={"focus": "customer:KHONG_CO"}).status_code == 404
    assert client.get("/admin/insights/journeys/khong_co").status_code == 404
