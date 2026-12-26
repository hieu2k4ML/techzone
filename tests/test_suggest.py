"""AI gợi ý trả lời cho nhân viên (LLM giả)."""
import pytest
from fastapi.testclient import TestClient

from app import llm
from app.main import app

client = TestClient(app)

ROUTER = {"intents": ["policy_faq"], "entities": {"order_id": None, "phone": None, "product_query": None, "issue_description": None},
          "sentiment": "neutral", "urgency": "normal", "wants_human": False, "confidence": 0.9, "clarifying_question": None}


@pytest.fixture
def fake_llm(monkeypatch):
    seen = {}

    def structured(*, role, system, messages, schema, **kw):
        if role == "router":
            return ROUTER
        if "suggestions" in schema["properties"]:
            seen["prompt"] = messages[0]["content"]
            seen["system"] = system
            doc_ids = [line[1:line.index("]")] for line in seen["prompt"].splitlines() if line.startswith("[")]
            return {"summary": "Khách hỏi thời hạn đổi trả", "next_action": "",
                    "suggestions": [
                        {"label": "Trả lời thẳng", "text": "Dạ, sản phẩm được đổi trong 30 ngày ạ.", "sources": doc_ids[:1] + ["bịa-nguồn"]},
                        {"label": "Đồng cảm", "text": "Dạ em rất tiếc... ", "sources": []},
                        {"label": "Trống", "text": "  ", "sources": []},
                    ]}
        return {"reply": "Dạ, đổi trong 30 ngày ạ.", "escalate": False, "escalate_reason": None, "answered": True, "policy_issues": []}

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", lambda **kw: ("draft", []))
    return seen


def test_suggest_returns_drafts_with_real_sources_only(fake_llm):
    user = "web_suggest100"
    client.post("/chat", json={"user_id": user, "text": "Mua laptop bị lỗi thì đổi trả trong bao lâu?"})
    r = client.post(f"/admin/conversations/{user}/suggest")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["summary"] == "Khách hỏi thời hạn đổi trả" and body["next_action"] is None
    assert [s["label"] for s in body["suggestions"]] == ["Trả lời thẳng", "Đồng cảm"]  # bản nháp rỗng bị bỏ
    first = body["suggestions"][0]
    assert all(src["id"] != "bịa-nguồn" for src in first["sources"])  # nguồn model bịa ra bị lọc
    assert {s["id"] for s in first["sources"]} <= {d["id"] for d in body["documents"]}
    assert body["documents"], "phải tra tài liệu theo câu hỏi của khách"
    assert "Mua laptop bị lỗi" in fake_llm["prompt"] and "Chưa xác thực khách" in fake_llm["prompt"]
    assert body["customer"] is None and body["based_on"] == 2
    # Gợi ý không thêm gì vào hội thoại
    assert len(client.get(f"/admin/conversations/{user}").json()["messages"]) == 2


def test_suggest_includes_customer_orders(fake_llm):
    from tests.factories import mk_customer, mk_order

    cust = mk_customer()
    order = mk_order(cust["customer_id"])
    client.post("/chat", json={"user_id": "web_suggest200", "text": "Đơn của mình tới đâu rồi?"})
    from app.graph import link_customer
    link_customer("web_suggest200", cust["customer_id"], "web")
    body = client.post("/admin/conversations/web_suggest200/suggest").json()
    assert body["customer"]["customer_id"] == cust["customer_id"] and order["order_id"] in body["customer"]["orders"]
    assert order["order_id"] in fake_llm["prompt"] and cust["name"] in fake_llm["prompt"]


def test_suggest_errors(monkeypatch, fake_llm):
    assert client.post("/admin/conversations/web_khong_co00/suggest").status_code == 404

    client.post("/chat", json={"user_id": "web_suggest300", "text": "Phí ship bao nhiêu?"})

    def broken(*, role, schema, **kw):
        if "suggestions" in schema["properties"]:
            raise RuntimeError("quota")
        return ROUTER

    monkeypatch.setattr(llm, "structured", broken)
    r = client.post("/admin/conversations/web_suggest300/suggest")
    assert r.status_code == 503 and "chưa soạn được" in r.json()["detail"]


@pytest.mark.real_auth
def test_suggest_requires_staff():
    assert client.post("/admin/conversations/web_suggest100/suggest").status_code == 401
