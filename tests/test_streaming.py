"""Web chat dạng stream (SSE): tiến độ từng bước, kết quả cuối, lỗi; kênh sự kiện hội thoại thay cho hỏi định kỳ."""
import asyncio
import json
import threading

import pytest
from fastapi.testclient import TestClient

from app import llm
from app.events import EventBus, bus
from app.graph import _Progress
from app.main import app

client = TestClient(app)


def parse_sse(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.split("\n\n"):
        lines = [ln for ln in block.splitlines() if ln and not ln.startswith(":")]
        if not lines:
            continue
        ev = next(ln[7:] for ln in lines if ln.startswith("event: "))
        data = json.loads(next(ln[6:] for ln in lines if ln.startswith("data: ")))
        out.append((ev, data))
    return out


@pytest.fixture
def fake_llm(monkeypatch):
    def structured(*, role, **kw):
        if role == "router":
            return {"intents": ["policy_faq"], "entities": {"order_id": None, "phone": None, "product_query": None,
                    "issue_description": None}, "sentiment": "neutral", "urgency": "normal", "wants_human": False,
                    "confidence": 0.9, "clarifying_question": None}
        return {"reply": "Dạ, sản phẩm được đổi trong 30 ngày ạ.", "escalate": False, "escalate_reason": None,
                "answered": True, "policy_issues": []}

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", lambda **kw: ("draft", []))


def test_stream_reports_progress_then_done(fake_llm):
    r = client.post("/chat/stream", json={"user_id": "web_stream1000", "text": "Đổi trả trong bao lâu?"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(r.text)
    kinds = [e for e, _ in events]
    assert kinds[0] == "status" and kinds[-1] == "done" and "error" not in kinds
    stages = [d["stage"] for e, d in events if e == "status"]
    assert stages[:3] == ["received", "router", "plan"]
    assert "agent" in stages and "compose" in stages
    assert any(d.get("agent") == "rag" and "Agent Chính sách" in d["label"] for e, d in events if e == "status")
    done = events[-1][1]
    assert done["reply"] == "Dạ, sản phẩm được đổi trong 30 ngày ạ." and done["turn_id"]
    # Câu trả lời đã lưu vào hội thoại như POST /chat
    assert client.get("/chat/web_stream1000/messages").json()["messages"][-1]["content"] == done["reply"]


def test_stream_error_event(monkeypatch, fake_llm):
    from app import runtime

    async def boom(*a, **kw):
        raise RuntimeError("x")

    monkeypatch.setattr(runtime, "handle_chat", boom)
    events = parse_sse(client.post("/chat/stream", json={"user_id": "web_stream2000", "text": "hi"}).text)
    assert events[-1] == ("error", {"status": 500, "detail": "Lỗi xử lý: RuntimeError"})


def test_stream_rate_limited(monkeypatch, fake_llm):
    from app import runtime
    from app.channels.telegram import RateLimited

    async def limited(*a, **kw):
        raise RateLimited(7)

    monkeypatch.setattr(runtime, "handle_chat", limited)
    ev, data = parse_sse(client.post("/chat/stream", json={"user_id": "web_stream3000", "text": "hi"}).text)[-1]
    assert ev == "error" and data["status"] == 429 and data["retry_after"] == 7


def test_customer_stream_requires_login():
    assert client.post("/customer/chat/stream", json={"text": "hi"}).status_code == 401
    assert client.get("/customer/chat/events").status_code == 401


def test_progress_follows_plan():
    p = _Progress()
    assert p.after("cache_lookup", {"cache_hit": None})["stage"] == "router"
    first = p.after("supervisor_plan", {"plan": ["order", "refund"]})
    assert first["agent"] == "order" and "tra cứu đơn" in first["label"]
    assert p.after("order_agent", {})["agent"] == "refund"
    assert p.after("refund_agent", {})["stage"] == "review"
    assert p.after("supervisor_review", {})["stage"] == "compose"
    assert p.after("finalize", {}) is None
    assert _Progress().after("cache_lookup", {"cache_hit": {"mode": "exact"}})["stage"] == "cache"


def test_bus_publish_from_other_thread():
    b = EventBus()

    async def main():
        with b.subscribe("web_x000000000") as q:
            assert b.subscribers("web_x000000000") == 1
            t = threading.Thread(target=b.publish, args=("web_x000000000", {"event": "conversation"}))
            t.start()
            t.join()
            return await asyncio.wait_for(q.get(), 2)

    assert asyncio.run(main()) == {"event": "conversation"}
    assert b.subscribers("web_x000000000") == 0  # rời đi thì huỷ đăng ký


def test_staff_actions_notify_open_chat(fake_llm):
    user = "web_stream_notify"
    client.post("/chat", json={"user_id": user, "text": "Đổi trả trong bao lâu?"})

    async def main():
        with bus.subscribe(user) as q:
            client.post(f"/admin/conversations/{user}/takeover")
            client.post("/admin/reply", json={"user_id": user, "text": "Em là nhân viên ạ"})
            client.post(f"/admin/conversations/{user}/release")
            got = []
            while not q.empty() or not got:
                got.append(await asyncio.wait_for(q.get(), 2))
            return got

    events = asyncio.run(main())
    assert len(events) >= 3 and all(e == {"event": "conversation"} for e in events)
