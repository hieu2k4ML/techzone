"""Kênh Telegram và web chat (giả lập Bot API bằng httpx.MockTransport, LLM giả; không gọi mạng)."""
import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import llm, main, runtime
from app.channels import telegram
from app.dedup import MemoryDeduper
from app.graph import build_graph, chat, link_customer



class FakeBotApi:
    """Ghi lại các lần gọi Bot API."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        assert "/botTEST:TOKEN/" in request.url.path
        body = json.loads(request.content or b"{}")
        self.calls.append((method, body))
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "techzone_test_bot"}})
        if str(body.get("chat_id")) == "403":
            return httpx.Response(403, json={"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"})
        return httpx.Response(200, json={"ok": True, "result": True})

    def sent(self) -> list[dict]:
        return [b for m, b in self.calls if m == "sendMessage"]


def make_client(api: FakeBotApi) -> telegram.TelegramClient:
    return telegram.TelegramClient("TEST:TOKEN", http=httpx.AsyncClient(transport=httpx.MockTransport(api)))


def update(update_id: int, chat_id: int = 777, **message) -> dict:
    return {"update_id": update_id, "message": {"message_id": update_id, "chat": {"id": chat_id, "type": "private"},
                                                "from": {"id": chat_id, "first_name": "Lan"}, **message}}


@pytest.fixture
def fake_llm(monkeypatch):
    def structured(*, system, **kw):
        if "ROUTER" in system:
            return {"intents": ["chitchat"], "entities": {"order_id": None, "phone": None, "product_query": None, "issue_description": None},
                    "sentiment": "neutral", "urgency": "normal", "wants_human": False, "confidence": 0.9, "clarifying_question": None}
        return {"reply": "Dạ em chào anh/chị", "escalate": False, "escalate_reason": None, "policy_issues": []}
    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", lambda **kw: ("draft", []))


# ---------------------------------------------------------------- hàm thuần
def test_parse_update():
    m = telegram.parse_update(update(1, text=" xin chào "))
    assert (m.user_id, m.chat_id, m.text) == ("tg_777", 777, "xin chào")
    c = telegram.parse_update(update(2, contact={"phone_number": "+84901234567", "user_id": 777}))
    assert c.contact_phone == "+84901234567" and c.own_contact
    other = telegram.parse_update(update(3, contact={"phone_number": "0900000000", "user_id": 555}))
    assert not other.own_contact
    group = {"update_id": 4, "message": {"chat": {"id": -1, "type": "group"}, "text": "hi"}}
    assert telegram.parse_update(group) is None
    assert telegram.parse_update({"update_id": 5, "edited_message": {}}) is None


def test_split_message_and_ids():
    chunks = telegram.split_message("a" * 5000 + "\n" + "b" * 100)
    assert all(len(c) <= 4096 for c in chunks) and "".join(chunks).replace("\n", "") == "a" * 5000 + "b" * 100
    assert telegram.chat_id_of("tg_123") == "123" and telegram.chat_id_of("web_1000000000") is None


def test_verify_secret(monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "telegram_webhook_secret", "s3cret")
    assert telegram.verify_secret("s3cret") and not telegram.verify_secret("x") and not telegram.verify_secret(None)


def test_resolved_mode(monkeypatch):
    from app.config import Settings
    assert Settings(telegram_bot_token="").resolved_telegram_mode() == "off"
    assert Settings(telegram_bot_token="t").resolved_telegram_mode() == "polling"
    assert Settings(telegram_bot_token="t", telegram_webhook_url="https://x/webhook/telegram").resolved_telegram_mode() == "webhook"


# ---------------------------------------------------------------- bot
def run_bot(api: FakeBotApi, updates: list[dict], on_chat=None, on_link=None):
    async def go():
        async def default_chat(user_id, text, channel):
            return {"reply": f"echo {text}", "intents": [], "agents": [], "escalated": False}

        async def default_link(user_id, phone):
            return None
        bot = telegram.TelegramBot(make_client(api), on_chat=on_chat or default_chat, on_link_phone=on_link or default_link,
                                   first_seen=MemoryDeduper(3600).first_seen)
        for u in updates:
            await bot.handle_update(u)
        await bot.client.close()
    asyncio.run(go())


def test_bot_start_text_and_duplicates():
    api = FakeBotApi()
    seen = []

    async def on_chat(user_id, text, channel):
        seen.append((user_id, text, channel))
        return {"reply": "Dạ có ạ", "intents": [], "agents": [], "escalated": False}
    run_bot(api, [update(1, text="/start"), update(2, text="Còn iPhone không?"), update(2, text="Còn iPhone không?"),
                  update(3, sticker={"file_id": "x"})], on_chat=on_chat)
    sent = api.sent()
    assert "Chia sẻ số điện thoại" in json.dumps(sent[0]["reply_markup"], ensure_ascii=False)
    assert sent[1] == {"chat_id": 777, "text": "Dạ có ạ"}
    assert "tin nhắn chữ" in sent[2]["text"] and len(sent) == 3  # update 2 gửi lại không bị xử lý lần nữa
    assert seen == [("tg_777", "Còn iPhone không?", "telegram")]
    assert ("sendChatAction", {"chat_id": 777, "action": "typing"}) in api.calls


def test_bot_contact_linking():
    api = FakeBotApi()
    linked = []

    async def on_link(user_id, phone):
        linked.append((user_id, phone))
        return {"name": "Nguyễn Văn A"} if phone == "0901" else None
    run_bot(api, [update(1, contact={"phone_number": "0901", "user_id": 777}),
                  update(2, contact={"phone_number": "0999", "user_id": 777}),
                  update(3, contact={"phone_number": "0901", "user_id": 12345})], on_link=on_link)
    sent = api.sent()
    assert "Nguyễn Văn A" in sent[0]["text"] and sent[0]["reply_markup"] == {"remove_keyboard": True}
    assert "chưa có đơn hàng" in sent[1]["text"]
    assert "số của chính mình" in sent[2]["text"]
    assert linked == [("tg_777", "0901"), ("tg_777", "0999")]  # contact của người khác không được dùng để xác thực


def test_bot_agent_error_sends_apology():
    api = FakeBotApi()

    async def boom(*a):
        raise RuntimeError("x")
    run_bot(api, [update(1, text="alo")], on_chat=boom)
    assert "sự cố" in api.sent()[0]["text"]


# ---------------------------------------------------------------- liên kết khách vào hội thoại
def test_link_customer_then_chat(fake_llm):
    g = build_graph()
    link_customer("tg_42", "C002", "telegram", graph=g)
    r = chat("tg_42", "Chào shop", graph=g, channel="telegram")
    assert r["customer_id"] == "C002"


# ---------------------------------------------------------------- API
@pytest.fixture
def bot_api(monkeypatch):
    api = FakeBotApi()
    bot = telegram.TelegramBot(make_client(api), on_chat=runtime.handle_chat, on_link_phone=runtime.link_phone, on_feedback=runtime.record_feedback,
                               first_seen=MemoryDeduper(3600).first_seen)
    monkeypatch.setattr(runtime.state, "bot", bot)
    return api


def test_webhook_endpoint(bot_api, fake_llm, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "telegram_webhook_secret", "s3cret")
    client = TestClient(main.app)
    u = update(901, chat_id=9001, text="Xin chào")
    assert client.post("/webhook/telegram", json=u).status_code == 401
    assert client.post("/webhook/telegram", json=u, headers={"X-Telegram-Bot-Api-Secret-Token": "s3cret"}).json() == {"ok": True}
    reply = bot_api.sent()[-1]
    assert (reply["chat_id"], reply["text"]) == (9001, "Dạ em chào anh/chị")
    up_button = reply["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    assert up_button.startswith("fb:") and up_button.endswith(":up")

    # Khách bấm 👍 -> ghi đánh giá, gỡ nút
    cq = {"update_id": 902, "callback_query": {"id": "cq1", "data": up_button, "from": {"id": 9001},
                                               "message": {"message_id": 77, "chat": {"id": 9001, "type": "private"}}}}
    client.post("/webhook/telegram", json=cq, headers={"X-Telegram-Bot-Api-Secret-Token": "s3cret"})
    assert ("editMessageReplyMarkup", {"chat_id": 9001, "message_id": 77, "reply_markup": {"inline_keyboard": []}}) in bot_api.calls
    assert client.get("/admin/analytics").json()["totals"]["feedback_up"] >= 1

    # Nhân viên trả lời từ dashboard -> gửi qua Telegram, và tiếp quản hội thoại
    conv = client.post("/admin/reply", json={"user_id": "tg_9001", "text": "Em là nhân viên ạ"}).json()
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant", "staff"]
    assert conv["mode"] == "staff" and conv["messages"][-1]["staff_name"] == "Quản trị viên"
    assert bot_api.sent()[-1]["text"].endswith("Em là nhân viên ạ")
    rows = client.get("/admin/conversations").json()
    assert next(r for r in rows if r["user_id"] == "tg_9001")["channel"] == "telegram"

    # Đang tiếp quản: tin của khách được lưu nhưng bot không trả lời
    n_sent = len(bot_api.sent())
    client.post("/webhook/telegram", json=update(903, chat_id=9001, text="Vâng ạ"), headers={"X-Telegram-Bot-Api-Secret-Token": "s3cret"})
    assert len(bot_api.sent()) == n_sent
    assert client.get("/admin/conversations/tg_9001").json()["messages"][-1]["content"] == "Vâng ạ"


def test_contact_links_customer_via_api(bot_api, fake_llm):
    from app.data_store import get_store
    phone = get_store().get_customer("C003")["phone"]
    client = TestClient(main.app)
    u = update(950, chat_id=9050, contact={"phone_number": "+84" + phone[1:], "user_id": 9050})
    client.post("/webhook/telegram", json=u)
    assert get_store().get_customer("C003")["name"] in bot_api.sent()[-1]["text"]
    assert client.get("/admin/conversations/tg_9050").json()["customer_id"] == "C003"


def test_staff_reply_telegram_failure(bot_api, fake_llm):
    client = TestClient(main.app)
    client.post("/webhook/telegram", json=update(960, chat_id=403, text="alo"))  # khách đã chặn bot
    r = client.post("/admin/reply", json={"user_id": "tg_403", "text": "x"})
    assert r.status_code == 502 and "Telegram" in r.json()["detail"]


def test_web_chat_cannot_use_telegram_thread(fake_llm):
    client = TestClient(main.app)
    assert client.post("/chat", json={"user_id": "tg_9001", "text": "hi"}).status_code == 422
    assert client.post("/chat", json={"user_id": "web_abc1230000", "text": "hi"}).status_code == 200
    msgs = client.get("/chat/web_abc1230000/messages").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert client.get("/chat/tg_9001/messages").status_code == 422


def test_channels_endpoint(monkeypatch):
    client = TestClient(main.app)
    monkeypatch.setattr(runtime.state, "bot", None)
    assert client.get("/channels").json()["telegram"] is False


def test_bot_run_retries_rate_limit_and_stops_on_bad_token():
    class Flaky(FakeBotApi):
        def __init__(self, first_error):
            super().__init__()
            self.first_error = first_error

        def __call__(self, request):
            method = request.url.path.rsplit("/", 1)[-1]
            if method == "getMe" and self.first_error:
                code, self.first_error = self.first_error, None
                self.calls.append((method, {}))
                return httpx.Response(code, json={"ok": False, "error_code": code, "description": "x",
                                                  "parameters": {"retry_after": 0}})
            return super().__call__(request)

    async def go(api, permanent=False):
        bot = telegram.TelegramBot(make_client(api), on_chat=None, on_link_phone=None, first_seen=None)
        await bot.run("webhook", webhook_url="https://x/webhook/telegram", webhook_secret="s")
        await bot.client.close()
        return bot

    api = Flaky(429)
    bot = asyncio.run(go(api))
    assert bot.ready and bot.username == "techzone_test_bot"
    assert [m for m, _ in api.calls] == ["getMe", "getMe", "setWebhook"]

    bad = Flaky(401)
    bad.first_error = 401
    bot = asyncio.run(go(bad))
    assert not bot.ready and "401" in bot.last_error and [m for m, _ in bad.calls] == ["getMe"]
