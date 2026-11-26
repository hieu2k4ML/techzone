"""Test API cho dashboard (LLM giả)."""
import pytest
from fastapi.testclient import TestClient

from app import llm
from app.data_store import get_store
from app.main import app

client = TestClient(app)


@pytest.fixture
def fake_llm(monkeypatch):
    def structured(*, system, **kw):
        if "ROUTER" in system:
            return {"intents": ["complaint"], "entities": {"order_id": None, "phone": None, "product_query": None, "issue_description": None},
                    "sentiment": "angry", "urgency": "high", "wants_human": True, "confidence": 0.9, "clarifying_question": None}
        return {"reply": "ok", "escalate": False, "escalate_reason": None, "policy_issues": []}
    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", lambda **kw: ("draft", []))


def test_chat_handoff_ticket_and_staff_reply(fake_llm):
    reg = client.post("/customer/register", json={"name": "Lê Thị Mai", "phone": "0987000111", "password": "matkhau123"})
    assert reg.status_code == 201
    h = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    cid = reg.json()["customer"]["customer_id"]
    r = client.post("/customer/chat", json={"text": "Cho gặp nhân viên"}, headers=h)
    assert r.status_code == 200 and r.json()["escalated"] and r.json()["customer_id"] == cid
    tid = r.json()["ticket_id"]
    assert any(t["ticket_id"] == tid for t in client.get("/admin/tickets").json())
    assert client.patch(f"/admin/tickets/{tid}", json={"status": "in_progress"}).json()["status"] == "in_progress"
    assert client.get("/admin/stats").json()["conversations"] >= 1

    conv = client.post("/admin/reply", json={"user_id": f"cus_{cid}", "text": "Chào chị, em là nhân viên hỗ trợ"}).json()
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant", "staff"]
    assert conv["customer_name"] == "Lê Thị Mai"
    # khách thấy tin nhân viên trong khung chat của mình
    assert client.get("/customer/chat/messages", headers=h).json()["messages"][-1]["role"] == "staff"


def test_refund_decision():
    store = get_store()
    req = store.add_refund_request({"order_id": "DH20001", "customer_id": "C001", "reason": "defective", "opened": True, "skus": None,
                                    "amount": 5_990_000, "decision": "needs_review", "status": "pending_human_review", "created_at": "2026-11-24T09:00:00"})
    rid = req["request_id"]
    r = client.patch(f"/admin/refunds/{rid}", json={"action": "approve", "note": "Đã xem video"})
    assert r.status_code == 200 and r.json()["status"] == "approved_pending_return"
    assert client.patch(f"/admin/refunds/{rid}", json={"action": "reject"}).status_code == 409


def test_validation():
    assert client.post("/chat", json={"user_id": "", "text": "hi"}).status_code == 422
    assert client.post("/chat", json={"user_id": "cus_C001", "text": "hi"}).status_code == 422  # khách lạ không mạo danh khách đăng nhập
    assert client.get("/demo/customers").status_code == 404  # trang mô phỏng đã bỏ
    assert client.post("/admin/reply", json={"user_id": "nobody", "text": "x"}).status_code == 404
