"""Workflow vận hành: Proactive, Root Cause Analysis, Knowledge Gap Discovery và Supervisor vận hành quyết định khi nào chạy."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import actions, llm
from app.config import get_settings
from app.data_store import get_store
from app.graph import chat, get_graph
from app.main import app
from app.persistence import get_persistence
from app.workflows import knowledge_gaps, ops, proactive, root_cause
from tests.factories import mk_customer, mk_order

client = TestClient(app)
ADMIN = {"username": "admin", "name": "Quản trị viên", "role": "admin"}


def alerts_for(customer_id, rule=None):
    return [a for a in proactive.list_alerts(customer_id=customer_id) if not rule or a["rule"] == rule]


# ------------------------------------------------------------------ Proactive
def test_late_delivery_alert_notification_and_auto_resolve():
    c = mk_customer()
    o = mk_order(c["customer_id"], status="shipping", eta_days=-2, carrier="GHTK")
    first = proactive.scan()
    [alert] = alerts_for(c["customer_id"], "late_delivery")
    assert alert["severity"] == "medium" and alert["alert_id"] in first["created"]
    rec = actions.get_action(alert["action_id"])
    assert rec["status"] == "pending_approval" and rec["requested_by"]["kind"] == "system" and "GHTK" in rec["params"]["message"]
    assert alert["alert_id"] in proactive.scan()["updated"]  # quét lại: không tạo trùng
    assert len(alerts_for(c["customer_id"], "late_delivery")) == 1

    done = actions.approve(rec["action_id"], ADMIN)
    assert done["status"] == "executed"
    msgs = get_graph().get_state({"configurable": {"thread_id": f"cus_{c['customer_id']}"}}).values["messages"]
    assert msgs[-1]["kind"] == "notification" and o["order_id"] in msgs[-1]["content"]

    # Đơn giao xong -> cảnh báo tự đóng
    get_persistence().orders.update(o["order_id"], {"status": "delivered", "delivered_at": get_settings().now().isoformat()})
    assert alert["alert_id"] in proactive.scan()["resolved"]


def test_resolved_alert_cancels_pending_notification():
    c = mk_customer()
    o = mk_order(c["customer_id"], status="confirmed", created_days_ago=get_settings().stuck_order_days + 1)
    proactive.scan()
    [alert] = alerts_for(c["customer_id"], "stuck_order")
    get_persistence().orders.update(o["order_id"], {"status": "shipping", "estimated_delivery": "2099-01-01"})
    proactive.scan()
    assert actions.get_action(alert["action_id"])["status"] == "cancelled"


def test_internal_sla_alerts_have_no_customer_message():
    c = mk_customer()
    req = get_store().add_refund_request({"order_id": "DH20001", "customer_id": c["customer_id"], "reason": "defective", "opened": True,
                                          "amount": 6_000_000, "decision": "needs_review", "status": "pending_human_review",
                                          "created_at": (get_settings().now() - timedelta(hours=30)).isoformat()})
    proactive.scan()
    [a] = [x for x in proactive.list_alerts() if x["key"] == f"refund_sla:{req['request_id']}"]
    assert a["severity"] == "high" and not a.get("action_id") and not a["customer_facing"]


@pytest.fixture
def fake_llm(monkeypatch):
    def structured(*, role, **kw):
        if role == "router":
            return {"intents": ["chitchat"], "entities": {"order_id": None, "phone": None, "product_query": None, "issue_description": None},
                    "sentiment": "neutral", "urgency": "normal", "wants_human": False, "confidence": 0.9, "clarifying_question": None}
        raise RuntimeError("tắt LLM kiểm duyệt")
    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", lambda **kw: ("", []))


def test_supervisor_mentions_open_issue_once(fake_llm):
    c = mk_customer()
    o = mk_order(c["customer_id"], status="shipping", eta_days=-1)
    proactive.scan()
    user = f"cus_{c['customer_id']}"
    r = chat(user, "Chào shop", customer_id=c["customer_id"])
    assert f"đơn {o['order_id']} của anh/chị đang giao chậm" in r["reply"]
    assert alerts_for(c["customer_id"], "late_delivery")[0]["mentioned_in_chat"]
    assert o["order_id"] not in chat(user, "Cảm ơn shop", customer_id=c["customer_id"])["reply"]  # không nhắc lại


# ------------------------------------------------------------------ Root Cause
def _turn(i, **kw):
    get_persistence().analytics.record_turn({"turn_id": f"rca{i}-{datetime.now().timestamp()}", "user_id": "web_rca0000000", "channel": "web",
                                             "intents": ["policy_faq"], "agents": [], "escalated": False, "latency_ms": 10, **kw})


def test_root_cause_groups_product_defects_and_bot_failures():
    c = mk_customer()
    store = get_store()
    for _ in range(3):
        o = mk_order(c["customer_id"], status="delivered", items=[("TB-SS-TABS10", 1)], delivered_days_ago=4)
        store.add_ticket({"type": "tech_support", "customer_id": c["customer_id"], "order_id": o["order_id"], "product_sku": "TB-SS-TABS10",
                          "summary": "Máy tính bảng tự khởi động lại", "status": "open", "created_at": root_cause.effective_now().isoformat()})
    for i in range(3):
        _turn(i, failed=True, errors=["router:router_failed"])
    report = root_cause.analyze(days=7, use_llm=False)
    product = next(c for c in report["causes"] if c["category"] == "product_defect" and c["key"] == "TB-SS-TABS10")
    assert product["count"] >= 3 and "Galaxy Tab" in product["title"] and product["recommendations"]
    bot = next(c for c in report["causes"] if c["category"] == "bot_failure" and c["key"] == "router:router_failed")
    assert "quota" in bot["hypothesis"] and bot["evidence"]
    assert report["summary_source"] == "template" and str(report["events"]) in report["summary"]


# ------------------------------------------------------------------ Knowledge gaps
def test_knowledge_gap_discovery_and_dedupe():
    for i, q in enumerate(["Có giao hàng sang Campuchia không?", "Shop có ship đi Campuchia không ạ", "Giao hàng quốc tế sang Campuchia được không"]):
        get_persistence().analytics.record_turn({"turn_id": f"kg{i}-{datetime.now().timestamp()}", "user_id": "web_kg00000000", "channel": "web",
                                                 "intents": ["policy_faq"], "agents": ["rag"], "escalated": False, "latency_ms": 5,
                                                 "question": q, "answered": False})
    out = knowledge_gaps.discover(days=1)
    gap = next(g for g in knowledge_gaps.list_gaps() if "campuchia" in g["key_tokens"])
    assert gap["gap_id"] in out["created"] and gap["count"] >= 2 and "campuchia" in gap["missing_terms"]
    assert "Campuchia" in gap["title"] and gap["suggestion"]
    again = knowledge_gaps.discover(days=1)  # chạy lại: không tạo lỗ hổng trùng
    assert gap["gap_id"] not in again["created"]
    assert client.patch(f"/admin/knowledge-gaps/{gap['gap_id']}", json={"status": "resolved", "note": "Đã thêm FAQ"}).json()["status"] == "resolved"


def test_data_lookup_questions_are_not_gaps():
    get_persistence().analytics.record_turn({"turn_id": f"kgx-{datetime.now().timestamp()}", "user_id": "web_kg20000000", "channel": "web",
                                             "intents": ["order_status"], "agents": ["order"], "escalated": False, "latency_ms": 5,
                                             "question": "Đơn DH10023 của em xoay vòng mãi", "answered": False})
    assert not any("DH10023" in i["question"] for i in knowledge_gaps.signals(days=1))


# ------------------------------------------------------------------ Supervisor vận hành
def test_ops_decisions_follow_signals():
    s = get_settings()
    base = {"hours_since_proactive": 0.1, "late_shipments_unalerted": 0, "complaints_24h": 0, "complaints_prev_24h": 0,
            "hours_since_rca": None, "unanswered_since_kg": 0, "hours_since_kg": 1}
    d = {x["capability"]: x for x in ops.decide(sig=base)}
    assert not any(x["run"] for x in d.values())
    d = {x["capability"]: x for x in ops.decide(sig={**base, "late_shipments_unalerted": 2, "complaints_24h": s.rca_min_events,
                                                     "unanswered_since_kg": s.kg_min_unanswered})}
    assert all(x["run"] for x in d.values()) and "2 đơn quá hạn" in d["proactive_support"]["reason"]
    cooled = {x["capability"]: x for x in ops.decide(sig={**base, "complaints_24h": 99, "hours_since_rca": 1})}
    assert not cooled["root_cause"]["run"] and "nghỉ" in cooled["root_cause"]["reason"]
    spike = {x["capability"]: x for x in ops.decide(sig={**base, "complaints_24h": 4, "complaints_prev_24h": 2})}
    assert spike["root_cause"]["run"] and "tăng 100%" in spike["root_cause"]["reason"]


def test_ops_ask_routes_goal_to_workflow():
    r = ops.ask("Vì sao tuần này khiếu nại tăng?", ADMIN)
    assert r["capability"] == "root_cause" and r["run"]["status"] == "done" and r["run"]["params"]["days"] == 7
    c = mk_customer()
    o = mk_order(c["customer_id"], status="delivered", items=[("AU-SONY-XM5", 1)], delivered_days_ago=3)
    r = ops.ask(f"So sánh phương án cho đơn {o['order_id']} bị lỗi", ADMIN)
    assert r["capability"] == "counterfactual" and r["run"]["result"]["recommended"] == "exchange"
    assert ops.ask("xin chào", ADMIN)["capability"] is None


def test_ops_api_cycle_and_runs():
    out = client.post("/admin/ops/cycle").json()
    assert {d["capability"] for d in out["decisions"]} == {"proactive_support", "root_cause", "knowledge_gaps"}
    assert client.get("/admin/ops/runs").json()
    assert "decisions" in client.get("/admin/ops/signals").json()
    caps = client.get("/admin/capabilities").json()
    assert {c["key"] for c in caps["capabilities"]} >= {"case_resolution", "counterfactual", "proactive_support", "root_cause", "knowledge_gaps"}
