"""Đăng nhập nhân viên, tiếp quản hội thoại, đánh giá + thống kê, giới hạn tần suất (LLM giả)."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import llm
from app.analytics import MemoryAnalyticsRepo, summarize
from app.auth import hash_password, verify_password
from app.config import get_settings
from app.main import app
from app.persistence import get_persistence
from app.ratelimit import MemoryRateLimiter

client = TestClient(app)


@pytest.fixture
def fake_llm(monkeypatch):
    def structured(*, system, **kw):
        if "ROUTER" in system:
            return {"intents": ["product_info"], "entities": {"order_id": None, "phone": None, "product_query": None, "issue_description": None},
                    "sentiment": "neutral", "urgency": "normal", "wants_human": False, "confidence": 0.9, "clarifying_question": None}
        return {"reply": "Dạ còn hàng ạ", "escalate": False, "escalate_reason": None, "policy_issues": []}
    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", lambda **kw: ("draft", []))


def login(username="admin", password="admin-password-for-tests"):
    return client.post("/auth/login", json={"username": username, "password": password})


def auth(token):
    return {"Authorization": f"Bearer {token}"}


# ------------------------------------------------------------------ đăng nhập
def test_password_hashing():
    h = hash_password("bí mật 123")
    assert h.startswith("scrypt$") and verify_password("bí mật 123", h)
    assert not verify_password("sai", h) and not verify_password("x", "rác")


@pytest.mark.real_auth
def test_admin_requires_login_and_roles():
    from app.auth import ensure_bootstrap_admin
    ensure_bootstrap_admin(get_persistence().staff)  # TestClient không chạy lifespan nên tự tạo admin
    assert client.get("/admin/stats").status_code == 401
    assert client.get("/admin/stats", headers=auth("not-a-valid-token")).status_code == 401
    assert login(password="sai").status_code == 401
    assert login(username="khong-co").status_code == 401

    r = login()
    assert r.status_code == 200 and r.json()["staff"]["role"] == "admin"
    admin = r.json()["access_token"]
    assert client.get("/admin/stats", headers=auth(admin)).status_code == 200
    assert client.get("/auth/me", headers=auth(admin)).json()["username"] == "admin"

    # Admin tạo nhân viên; nhân viên làm được việc thường nhưng không quản lý được tài khoản
    r = client.post("/admin/staff", headers=auth(admin), json={"username": "lan.nv", "name": "Lan", "role": "agent", "password": "matkhau123"})
    assert r.status_code == 201 and "password_hash" not in r.json()
    assert client.post("/admin/staff", headers=auth(admin),
                       json={"username": "lan.nv", "name": "X", "role": "agent", "password": "matkhau123"}).status_code == 409
    agent = login("lan.nv", "matkhau123").json()["access_token"]
    assert client.get("/admin/tickets", headers=auth(agent)).status_code == 200
    assert client.get("/admin/staff", headers=auth(agent)).status_code == 403

    # Đổi mật khẩu
    assert client.post("/auth/password", headers=auth(agent), json={"old_password": "sai", "new_password": "moi12345"}).status_code == 400
    assert client.post("/auth/password", headers=auth(agent), json={"old_password": "matkhau123", "new_password": "moi12345"}).status_code == 204
    assert login("lan.nv", "matkhau123").status_code == 401 and login("lan.nv", "moi12345").status_code == 200

    # Khoá tài khoản: token đang dùng mất hiệu lực ngay
    assert client.patch("/admin/staff/lan.nv", headers=auth(admin), json={"active": False}).json()["active"] is False
    assert client.get("/admin/tickets", headers=auth(agent)).status_code == 401
    # Không tự khoá chính mình
    assert client.patch("/admin/staff/admin", headers=auth(admin), json={"active": False}).status_code == 400


@pytest.mark.real_auth
def test_login_rate_limit(monkeypatch):
    monkeypatch.setattr(get_settings(), "rate_limit_login_per_5min", 3)
    limiter = MemoryRateLimiter()
    monkeypatch.setattr("app.api.auth_routes.get_limiter", lambda: limiter)
    codes = [login(password="sai").status_code for _ in range(4)]
    assert codes == [401, 401, 401, 429]


# ------------------------------------------------------------------ tiếp quản
def test_takeover_pauses_bot_and_release_resumes(fake_llm):
    user = "web_takeover10"
    r = client.post("/chat", json={"user_id": user, "text": "Còn iPhone không?"}).json()
    assert r["reply"] == "Dạ còn hàng ạ" and not r["paused"] and r["turn_id"]

    conv = client.post(f"/admin/conversations/{user}/takeover").json()
    assert conv["mode"] == "staff" and conv["assigned_to"] == "admin"
    r = client.post("/chat", json={"user_id": user, "text": "Alo shop?"}).json()
    assert r["paused"] and r["reply"] == "" and r["assigned_to"] == "admin"

    msgs = client.get(f"/chat/{user}/messages").json()
    assert [m["role"] for m in msgs["messages"]] == ["user", "assistant", "user"]
    assert msgs["mode"] == "staff" and all(m["ts"] for m in msgs["messages"])
    assert client.get("/admin/stats").json()["staff_mode_conversations"] == 1

    assert client.post(f"/admin/conversations/{user}/release").json()["mode"] == "bot"
    assert client.post("/chat", json={"user_id": user, "text": "Giá bao nhiêu?"}).json()["reply"] == "Dạ còn hàng ạ"
    assert client.post("/admin/conversations/web_chua_co000/takeover").status_code == 404


def test_release_clears_escalated_and_customer_can_cancel_handoff(fake_llm):
    user = "web_handoff_cancel"
    client.post("/chat", json={"user_id": user, "text": "hi"})
    rows = get_persistence().conversations

    # Nhân viên trả lời rồi trả lại cho bot: hết "cần người hỗ trợ"
    rows.touch(user, channel="web", customer_id=None, last_message="x", last_role="user", message_count=2, escalated=True)
    client.post("/admin/reply", json={"user_id": user, "text": "ok nhé"})
    conv = client.post(f"/admin/conversations/{user}/release").json()
    assert conv["mode"] == "bot" and conv["escalated"] is False

    # Khách bấm chuyển nhân viên rồi đổi ý: bot trả lời lại, phiếu được đóng
    ticket = client.post(f"/chat/{user}/handoff").json()["ticket_id"]
    conv = client.post(f"/chat/{user}/handoff/cancel").json()
    assert conv["mode"] == "bot" and not conv["escalated"] and "huỷ" in conv["messages"][-1]["content"]
    assert next(t for t in client.get("/admin/tickets").json() if t["ticket_id"] == ticket)["status"] == "resolved"

    # Nhân viên đã nhận thì không huỷ được
    client.post(f"/admin/conversations/{user}/takeover")
    assert client.post(f"/chat/{user}/handoff/cancel").status_code == 409


def test_staff_reply_takes_over_and_records_actor(fake_llm):
    user = "web_takeover20"
    client.post("/chat", json={"user_id": user, "text": "hi"})
    conv = client.post("/admin/reply", json={"user_id": user, "text": "Chào anh"}).json()
    assert conv["mode"] == "staff" and conv["messages"][-1]["staff_name"] == "Quản trị viên"

    store_req = get_persistence().refunds.add({"order_id": "DH20001", "customer_id": "C001", "reason": "defective", "opened": True,
                                               "amount": 1, "decision": "needs_review", "status": "pending_human_review", "created_at": "x"})
    r = client.patch(f"/admin/refunds/{store_req['request_id']}", json={"action": "reject", "note": "thiếu ảnh"}).json()
    assert r["decided_by"] == "admin"


# ------------------------------------------------------------------ đánh giá + thống kê
def test_feedback_and_analytics(fake_llm):
    user = "web_feedback10"
    t1 = client.post("/chat", json={"user_id": user, "text": "a"}).json()["turn_id"]
    t2 = client.post("/chat", json={"user_id": user, "text": "b"}).json()["turn_id"]
    assert client.post(f"/chat/{user}/feedback", json={"turn_id": t1, "rating": "up"}).status_code == 200
    assert client.post(f"/chat/{user}/feedback", json={"turn_id": t2, "rating": "down", "comment": "chưa đúng ý"}).status_code == 200
    # Không chấm hộ hội thoại khác, không chấm lượt không tồn tại
    assert client.post("/chat/web_other00000/feedback", json={"turn_id": t1, "rating": "down"}).status_code == 404
    assert client.post(f"/chat/{user}/feedback", json={"turn_id": "nope", "rating": "up"}).status_code == 404

    msgs = client.get(f"/chat/{user}/messages").json()["messages"]
    assert [m.get("turn_id") for m in msgs if m["role"] == "assistant"] == [t1, t2]

    a = client.get("/admin/analytics?days=7").json()
    assert a["totals"]["turns"] >= 2 and a["totals"]["feedback_down"] >= 1
    assert any(n["comment"] == "chưa đúng ý" for n in a["recent_negative"])
    assert any(i["name"] == "product_info" for i in a["intents"])
    assert len(a["daily"]) == 7
    assert client.get("/admin/analytics?days=0").status_code == 422


def test_summarize_math():
    repo = MemoryAnalyticsRepo()
    now = datetime(2026, 11, 24, 10, tzinfo=timezone.utc)
    for i, (esc, lat) in enumerate([(False, 100), (True, 300), (False, 200), (False, 400)]):
        repo.record_turn({"turn_id": f"t{i}", "user_id": f"u{i % 2}", "channel": "web" if i < 3 else "telegram",
                          "intents": ["order_status"], "agents": ["order"], "escalated": esc, "latency_ms": lat, "failed": i == 3,
                          "created_at": now - timedelta(days=i)})
    repo.record_turn({"turn_id": "old", "user_id": "u9", "channel": "web", "intents": [], "agents": [], "escalated": False,
                      "latency_ms": 1, "created_at": now - timedelta(days=30)})
    repo.record_feedback("t0", "u0", "up", None)
    repo.record_feedback("t1", "u1", "down", "x")
    s = summarize(repo, days=7, now=now)
    t = s["totals"]
    assert (t["turns"], t["conversations"], t["escalations"], t["failures"]) == (4, 2, 1, 1)
    assert t["escalation_rate"] == 0.25 and t["avg_latency_ms"] == 250 and t["csat"] == 0.5
    assert s["channels"] == [{"name": "web", "count": 3}, {"name": "telegram", "count": 1}]
    assert [d["turns"] for d in s["daily"]] == [0, 0, 0, 1, 1, 1, 1]


# ------------------------------------------------------------------ giới hạn tần suất
def test_memory_rate_limiter():
    lim = MemoryRateLimiter()
    run = asyncio.run
    results = [run(lim.hit("k", 3, 60)).allowed for _ in range(4)]
    assert results == [True, True, True, False]
    assert run(lim.hit("k", 3, 60)).retry_after >= 1
    assert run(lim.hit("other", 3, 60)).allowed


def test_chat_rate_limited(fake_llm, monkeypatch):
    monkeypatch.setattr(get_settings(), "rate_limit_user_per_minute", 2)
    limiter = MemoryRateLimiter()
    monkeypatch.setattr("app.runtime.get_limiter", lambda: limiter)
    user = "web_spammer000"
    codes = [client.post("/chat", json={"user_id": user, "text": "x"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    r = client.post("/chat", json={"user_id": user, "text": "x"})
    assert int(r.headers["Retry-After"]) >= 1
