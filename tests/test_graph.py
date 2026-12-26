"""Test luồng LangGraph với LLM giả (không tốn tiền API). Agent giả vẫn gọi tool thật để kiểm tra xác thực/state."""
import json

import pytest

from app import llm
from app.data_store import get_store
from app.graph import build_graph, chat


def router_result(intents, order_id=None, phone=None, wants_human=False, confidence=0.95, question=None, sentiment="neutral"):
    return {"intents": intents, "entities": {"order_id": order_id, "phone": phone, "product_query": None, "issue_description": None},
            "sentiment": sentiment, "urgency": "normal", "wants_human": wants_human, "confidence": confidence, "clarifying_question": question}


@pytest.fixture
def fake_llm(monkeypatch):
    calls = {"router": None, "agents": [], "review_escalate": False}

    def structured(*, system, messages, schema, **kw):
        if "ROUTER" in system:
            return calls["router"]
        drafts = messages[0]["content"]
        return {"reply": f"[supervisor] {drafts[-200:]}", "escalate": calls["review_escalate"], "escalate_reason": None, "policy_issues": []}

    def run_tool_loop(*, system, tools, ctx, messages, **kw):
        names = [t.name for t in tools]
        calls["agents"].append(names[0])
        trace = []
        if "get_order" in names and "check_refund_eligibility" not in names:
            # giả lập model gọi get_order với SĐT trích từ router
            brief = messages[0]["content"]
            phone = json.loads(brief.split("Phân loại của Router: ")[1].split("\n")[0])["entities"]["phone"]
            tool = next(t for t in tools if t.name == "get_order")
            try:
                out = tool.run(ctx, {"order_id": "DH20002", "phone": phone})
                trace.append({"tool": "get_order", "input": {}, "output": out, "is_error": False})
                return "Đơn DH20002 đang giao", trace
            except Exception as e:
                trace.append({"tool": "get_order", "input": {}, "output": str(e), "is_error": True})
                return "Anh/chị cho em xin SĐT đặt hàng", trace
        return f"draft from {names[0]}", trace

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", run_tool_loop)
    return calls


def test_linked_customer_order_flow(fake_llm):
    fake_llm["router"] = router_result(["order_status"], order_id="DH20002")
    g = build_graph()
    r = chat("cus_C001", "Đơn DH20002 của tôi tới đâu rồi?", graph=g, customer_id="C001")
    assert r["agents"] == ["order"] and not r["escalated"] and r["customer_id"] == "C001"
    assert fake_llm["agents"] == ["get_order"]
    # lịch sử hội thoại được giữ theo thread
    state = g.get_state({"configurable": {"thread_id": "cus_C001"}}).values
    assert [m["role"] for m in state["messages"]] == ["user", "assistant"]


def test_unverified_user_verifies_by_phone(fake_llm):
    g = build_graph()
    fake_llm["router"] = router_result(["order_status"], order_id="DH20002")
    r1 = chat("web_9999000000", "Đơn DH20002 sao rồi", graph=g)
    assert r1["customer_id"] is None
    phone = get_store().get_customer("C001")["phone"]
    fake_llm["router"] = router_result(["order_status"], order_id="DH20002", phone=phone)
    r2 = chat("web_9999000000", phone, graph=g)
    assert r2["customer_id"] == "C001"  # đã xác thực và lưu vào state của thread


def test_multi_intent_runs_in_priority_order(fake_llm):
    fake_llm["router"] = router_result(["refund", "order_status"], order_id="DH20002")
    r = chat("cus_C001", "Đơn DH20002 chưa giao thì cho tôi huỷ và hoàn tiền", graph=build_graph(), customer_id="C001")
    assert r["agents"] == ["order", "refund"]


def test_wants_human_goes_to_handoff(fake_llm):
    fake_llm["router"] = router_result(["complaint"], wants_human=True, sentiment="angry")
    r = chat("cus_C002", "Cho tôi gặp nhân viên ngay!", graph=build_graph(), customer_id="C002")
    assert r["escalated"] and r["ticket_id"] and r["agents"] == []
    assert "mã phiếu" in r["reply"]


def test_low_confidence_asks_clarification(fake_llm):
    fake_llm["router"] = router_result(["other"], confidence=0.3, question="Anh/chị cần hỗ trợ về đơn hàng, sản phẩm hay lỗi kỹ thuật ạ?")
    r = chat("cus_C003", "alo", graph=build_graph(), customer_id="C003")
    assert r["reply"].startswith("Anh/chị cần hỗ trợ") and r["agents"] == []


def test_supervisor_escalation(fake_llm):
    fake_llm["router"] = router_result(["tech_support"])
    fake_llm["review_escalate"] = True
    r = chat("cus_C004", "Laptop không lên nguồn", graph=build_graph(), customer_id="C004")
    assert r["agents"] == ["tech"] and r["escalated"]


def test_chitchat_skips_agents(fake_llm):
    fake_llm["router"] = router_result(["chitchat"])
    r = chat("cus_C005", "Chào shop", graph=build_graph(), customer_id="C005")
    assert r["agents"] == [] and r["reply"].startswith("[supervisor]")
