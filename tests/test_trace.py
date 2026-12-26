"""Vết xử lý từng lượt (agent, confidence, độ trễ, token) cho dashboard nhân viên."""
from fastapi.testclient import TestClient

from app import gemini_llm, llm
from app.main import app

client = TestClient(app)


def test_count_usage_accumulates_per_turn():
    u = gemini_llm.start_usage()
    gemini_llm._count_usage({"usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20, "thoughtsTokenCount": 5, "totalTokenCount": 125}})
    gemini_llm._count_usage({"usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2, "totalTokenCount": 12}})
    gemini_llm._count_usage({})  # phản hồi không có usageMetadata: vẫn tính 1 lần gọi
    assert {k: u[k] for k in ("prompt", "output", "total", "calls")} == {"prompt": 110, "output": 27, "total": 137, "calls": 3}


def test_usage_cost_by_model_and_role(monkeypatch):
    from app.config import get_settings
    from app.observability import tracing
    monkeypatch.setattr(get_settings(), "model_prices_json", '{"default": [1.0, 2.0], "m-cheap": [0.1, 0.4]}')
    u = gemini_llm.start_usage()
    with tracing.role("router"):
        gemini_llm.add_usage("m-cheap-001", 1_000_000, 500_000)  # tiền tố khớp "m-cheap"
    with tracing.role("supervisor"):
        gemini_llm.add_usage("khac", 1000, 1000)                # không có trong bảng: giá "default"
    assert u["cost_usd"] == round(0.1 + 0.2 + 0.001 + 0.002, 8)
    assert u["by_model"]["m-cheap-001"]["calls"] == 1 and u["by_role"]["supervisor"]["tokens"] == 2000


def test_staff_conversation_has_trace_customer_api_does_not(monkeypatch):
    def structured(*, role, **kw):
        if role == "router":
            gemini_llm._count_usage({"usageMetadata": {"totalTokenCount": 300}})  # giả lập một lần gọi Gemini
            return {"intents": ["policy_faq"], "entities": {"order_id": None, "phone": None, "product_query": None,
                    "issue_description": None}, "sentiment": "neutral", "urgency": "normal", "wants_human": False,
                    "confidence": 0.87, "clarifying_question": None}
        return {"reply": "Đổi trả trong 7 ngày ạ.", "escalate": False, "escalate_reason": None, "answered": True, "policy_issues": []}

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", lambda **kw: ("draft", []))
    user = "web_trace10000"
    assert client.post("/chat", json={"user_id": user, "text": "Đổi trả mấy ngày?"}).status_code == 200

    bot = [m for m in client.get(f"/admin/conversations/{user}").json()["messages"] if m["role"] == "assistant"][-1]
    t = bot["trace"]
    assert t["intents"] == ["policy_faq"] and t["agents"] == ["rag"]
    assert abs(t["confidence"] - 0.87) < 1e-6 and t["tokens"] == 300 and t["llm_calls"] == 1
    assert t["latency_ms"] >= 0 and not t["escalated"] and not t["failed"]

    # API phía khách không lộ vết xử lý nội bộ, chỉ có tên agent đã trả lời
    public = client.get(f"/chat/{user}/messages").json()["messages"]
    assert all(m.get("trace") is None for m in public)
    assert public[-1]["agents"] == ["rag"] and public[-1]["escalated"] is False


def test_summarize_steps_masks_phone_and_collects_refs():
    from app.graph import summarize_steps

    results = {
        "order": {"trace": [{"tool": "get_order", "input": {"order_id": "DH10001", "phone": "0901234567"}, "output": {"order": {}}, "is_error": False}]},
        "rag": {"trace": [
            {"tool": "search_knowledge", "input": {"query": "đổi trả", "doc_type": None},
             "output": {"results": [{"id": "doi-tra#1", "source": "Đổi trả > Điều kiện", "url": None}]}, "is_error": False},
            {"tool": "_loop", "output": "x", "is_error": True},
        ]},
    }
    steps = summarize_steps(results)
    assert [s["tool"] for s in steps] == ["get_order", "search_knowledge"]
    assert steps[0]["input"] == {"order_id": "DH10001", "phone": "•••567"}
    assert steps[1]["input"] == {"query": "đổi trả"} and steps[1]["refs"][0]["source"] == "Đổi trả > Điều kiện"
