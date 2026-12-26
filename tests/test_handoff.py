"""Nút "Chuyển nhân viên" khi bot không trả lời được (LLM giả)."""
import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import llm, runtime
from app.channels import telegram
from app.dedup import MemoryDeduper
from app.main import app

client = TestClient(app)


@pytest.fixture
def fake_llm(monkeypatch):
    state = {"answered": False}

    def structured(*, role, **kw):
        if role == "router":
            return {"intents": ["policy_faq"], "entities": {"order_id": None, "phone": None, "product_query": None,
                    "issue_description": None}, "sentiment": "neutral", "urgency": "normal", "wants_human": False,
                    "confidence": 0.9, "clarifying_question": None}
        return {"reply": "Dạ, em chưa có thông tin về việc này ạ.", "escalate": False, "escalate_reason": None,
                "answered": state["answered"], "policy_issues": []}

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", lambda **kw: ("draft", []))
    return state


def test_unanswered_shows_button_and_handoff_flow(fake_llm):
    user = "web_handoff100"
    r = client.post("/chat", json={"user_id": user, "text": "Shop có bán xe máy điện không?"}).json()
    assert r["suggest_handoff"] and not r["escalated"]
    msgs = client.get(f"/chat/{user}/messages").json()["messages"]
    assert msgs[-1]["suggest_handoff"] is True

    h = client.post(f"/chat/{user}/handoff")
    assert h.status_code == 200 and h.json()["ticket_id"].startswith("TK") and not h.json()["already"]
    conv = h.json()["conversation"]
    assert conv["mode"] == "staff" and conv["assigned_to"] is None
    assert "chuyển cuộc trò chuyện cho nhân viên" in conv["messages"][-1]["content"]
    assert any(t["ticket_id"] == h.json()["ticket_id"] and t["reason"] == "customer_button" for t in client.get("/admin/tickets").json())
    assert client.get("/admin/stats").json()["waiting_handoff"] == 1

    # Bấm lại: không tạo phiếu mới; bot im lặng chờ nhân viên
    assert client.post(f"/chat/{user}/handoff").json()["already"]
    assert client.post("/chat", json={"user_id": user, "text": "Alo?"}).json()["paused"]

    # Nhân viên trả lời = nhận hội thoại
    conv = client.post("/admin/reply", json={"user_id": user, "text": "Dạ em là nhân viên ạ"}).json()
    assert conv["assigned_to"] == "admin" and client.get("/admin/stats").json()["waiting_handoff"] == 0


def test_answered_has_no_button(fake_llm):
    fake_llm["answered"] = True
    r = client.post("/chat", json={"user_id": "web_handoff200", "text": "Phí ship bao nhiêu?"}).json()
    assert not r["suggest_handoff"]
    assert not client.get("/chat/web_handoff200/messages").json()["messages"][-1].get("suggest_handoff")


def test_handoff_requires_conversation():
    assert client.post("/chat/web_chua_chat0/handoff").status_code == 404


def test_customer_handoff(fake_llm):
    reg = client.post("/customer/register", json={"name": "Hà", "phone": "0933444555", "password": "matkhau123"}).json()
    h = {"Authorization": f"Bearer {reg['access_token']}"}
    assert client.post("/customer/chat", json={"text": "xe máy điện?"}, headers=h).json()["suggest_handoff"]
    r = client.post("/customer/chat/handoff", headers=h)
    assert r.status_code == 200 and r.json()["conversation"]["user_id"] == f"cus_{reg['customer']['customer_id']}"


def test_telegram_handoff_button(fake_llm, monkeypatch):
    calls = []

    def api(request: httpx.Request):
        body = json.loads(request.content or b"{}")
        calls.append((request.url.path.rsplit("/", 1)[-1], body))
        return httpx.Response(200, json={"ok": True, "result": True})

    async def go():
        bot = telegram.TelegramBot(telegram.TelegramClient("T:K", http=httpx.AsyncClient(transport=httpx.MockTransport(api))),
                                   on_chat=runtime.handle_chat, on_link_phone=runtime.link_phone, first_seen=MemoryDeduper(60).first_seen,
                                   on_feedback=runtime.record_feedback, on_handoff=runtime.request_handoff)
        msg = {"message_id": 1, "chat": {"id": 7001, "type": "private"}, "from": {"id": 7001}, "text": "xe máy điện?"}
        await bot.handle_update({"update_id": 1, "message": msg})
        reply = [b for m, b in calls if m == "sendMessage"][-1]
        assert reply["reply_markup"]["inline_keyboard"][-1] == [telegram.HANDOFF_BUTTON]
        cq = {"id": "c1", "data": "handoff", "from": {"id": 7001}, "message": {"message_id": 9, "chat": {"id": 7001, "type": "private"}}}
        await bot.handle_update({"update_id": 2, "callback_query": cq})
        await bot.client.close()

    asyncio.run(go())
    sent = [b["text"] for m, b in calls if m == "sendMessage"]
    assert "chuyển cuộc trò chuyện cho nhân viên" in sent[-1]
    assert client.get("/admin/conversations/tg_7001").json()["mode"] == "staff"
