"""Semantic cache: 3 tầng tra cứu (exact / vector / từ khoá), an toàn dữ liệu cá nhân, phiên bản tri thức, TTL,
và tích hợp vào chatbot CSKH (bỏ qua Router + agent) và trợ lý hướng dẫn (bỏ qua LLM)."""
import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import llm, semantic_cache
from app.config import get_settings
from app.graph import chat
from app.main import app
from app.persistence import get_persistence
from app.semantic_cache import MemoryCacheStore, SemanticCache, get_cache

client = TestClient(app)


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(get_settings(), "semantic_cache_enabled", True)
    get_cache().clear()
    yield
    get_cache().clear()


def test_exact_and_lexical_hits(enabled):
    c = SemanticCache(MemoryCacheStore())
    assert c.put("support_faq", "Chính sách đổi trả thế nào?", "Đổi trả trong 30 ngày với lỗi nhà sản xuất.")
    assert c.lookup("support_faq", "chính sách ĐỔI TRẢ thế nào")["mode"] == "exact"
    hit = c.lookup("support_faq", "Chính sách đổi trả ra sao vậy shop?")
    assert hit and hit["mode"] == "lexical" and hit["answer"].startswith("Đổi trả")
    assert c.lookup("support_faq", "Chính sách bảo hành laptop thế nào?") is None
    assert c.lookup("support_faq", "chính sách đổi trả thế nào", strict=True)["mode"] == "exact"
    assert c.lookup("support_faq", "Chính sách đổi trả ra sao vậy shop?", strict=True) is None  # trước Router: không dùng từ khoá


def test_numbers_must_match(enabled):
    c = SemanticCache(MemoryCacheStore())
    c.put("support_faq", "Trả góp 6 tháng cần điều kiện gì?", "...")
    assert c.lookup("support_faq", "Trả góp 12 tháng cần điều kiện gì?") is None


def test_privacy_and_context_rules(enabled):
    c = SemanticCache(MemoryCacheStore())
    assert not c.put("support_faq", "Đơn DH10023 giao tới đâu rồi?", "Đang giao")
    assert not c.put("support_faq", "Số 0912345678 có đặt đơn không?", "...")
    assert not c.put("support_faq", "Phí giao hàng bao nhiêu?", "Gọi 0912345678 để hỏi")  # câu trả lời có SĐT
    assert not c.put("support_faq", "Còn cái đó thì sao?", "...")  # nói tiếp ngữ cảnh, không tự đứng được
    assert c.lookup("support_faq", "Đơn DH10023 giao tới đâu rồi?") is None


def test_version_and_ttl_invalidate(enabled, monkeypatch):
    c = SemanticCache(MemoryCacheStore())
    c.put("guide", "Làm sao đăng ký tài khoản?", "Bấm Tài khoản rồi chọn Đăng ký.")
    assert c.lookup("guide", "Làm sao đăng ký tài khoản?")
    monkeypatch.setattr(semantic_cache, "knowledge_version", lambda ns: "tai-lieu-moi")
    assert c.lookup("guide", "Làm sao đăng ký tài khoản?") is None  # tài liệu đổi -> cache cũ không dùng
    monkeypatch.undo()
    monkeypatch.setattr(get_settings(), "semantic_cache_enabled", True)
    c2 = SemanticCache(MemoryCacheStore())
    c2.put("guide", "Làm sao đăng ký tài khoản?", "x", ttl_hours=1)
    c2.store.rows[0]["expires_at"] -= timedelta(hours=2)
    assert c2.lookup("guide", "Làm sao đăng ký tài khoản?") is None


def test_vector_tier_with_fake_embeddings(enabled):
    topics = ["giao hang", "phi", "bao hanh", "tra gop"]

    def embed(text):
        t = semantic_cache.normalize(text)
        return [float(k in t or k.replace(" ", "") in t) for k in topics] + [0.05]

    c = SemanticCache(MemoryCacheStore(), embed, "fake")
    c.put("support_faq", "Phí giao hàng bao nhiêu?", "Miễn phí từ 1.000.000đ")
    hit = c.lookup("support_faq", "Tiền phí giao hàng là bao nhiêu vậy")
    assert hit and hit["mode"] == "vector" and hit["similarity"] >= 0.92
    assert c.lookup("support_faq", "Bảo hành trả góp thế nào") is None


def _router(intents):
    return {"intents": intents, "entities": {"order_id": None, "phone": None, "product_query": None, "issue_description": None},
            "sentiment": "neutral", "urgency": "normal", "wants_human": False, "confidence": 0.95, "clarifying_question": None}


def test_support_bot_reuses_faq_answer_and_skips_router(enabled, monkeypatch):
    calls = {"router": 0, "agents": 0, "review": 0}

    def structured(*, role, **kw):
        if role == "router":
            calls["router"] += 1
            return _router(["policy_faq"])
        calls["review"] += 1
        return {"reply": "Đơn từ 1.000.000đ được miễn phí giao hàng tiêu chuẩn ạ.", "escalate": False, "escalate_reason": None,
                "answered": True, "policy_issues": []}

    def run_tool_loop(**kw):
        calls["agents"] += 1
        # Như thật: Tool.run trả JSON dạng chuỗi
        return "draft", [{"tool": "search_knowledge", "input": {"query": "phí giao hàng"}, "is_error": False,
                          "output": json.dumps({"results": [{"id": "giao-hang#1", "source": "Giao hàng > Phí giao hàng"}]})}]

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", run_tool_loop)
    first = chat("web_cache_a000", "Phí giao hàng của shop là bao nhiêu?")
    assert not first["cache_hit"] and calls == {"router": 1, "agents": 1, "review": 1}
    again = chat("web_cache_b000", "phí giao hàng của shop là bao nhiêu")  # khách khác, cùng câu hỏi
    assert again["cache_hit"] and again["reply"] == first["reply"] and again["agents"] == ["rag"]
    assert calls == {"router": 1, "agents": 1, "review": 1}  # không gọi thêm LLM nào
    paraphrase = chat("web_cache_c000", "Phí giao hàng của shop là bao nhiêu thế?")  # gần nghĩa: Router chạy, agent + kiểm duyệt bỏ qua
    assert paraphrase["cache_hit"] and calls == {"router": 2, "agents": 1, "review": 1}
    turns = {t["turn_id"]: t for t in get_persistence().analytics.turns_since(get_settings().now().replace(year=2000).astimezone())}
    assert turns[again["turn_id"]]["cache_hit"] and any(s["tool"] == "semantic_cache" for s in turns[again["turn_id"]]["steps"])
    # Tài liệu tham chiếu lấy được từ đầu ra dạng chuỗi JSON của tool (hiện ở Workspace)
    assert turns[first["turn_id"]]["steps"][1]["refs"][0]["source"] == "Giao hàng > Phí giao hàng"
    stats = client.get("/admin/cache").json()
    assert stats["namespaces"]["support_faq"]["entries"] >= 1 and stats["namespaces"]["support_faq"]["hits"] >= 2


def test_personal_or_escalated_answers_not_cached(enabled, monkeypatch):
    def structured(*, role, **kw):
        if role == "router":
            return _router(["order_status"])
        return {"reply": "Đơn của anh Minh đang giao", "escalate": False, "escalate_reason": None, "answered": True, "policy_issues": []}

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", lambda **kw: ("draft", []))
    chat("web_cache_p100", "Đơn hàng của em đang ở đâu rồi shop?")
    assert get_cache().stats()["namespaces"]["support_faq"]["entries"] == 0


def test_guide_bot_cache(enabled, monkeypatch):
    monkeypatch.setattr(get_settings(), "web_guest_bot", "guide")
    calls = []

    def structured(**kw):
        calls.append(1)
        return {"reply": "Dạ anh/chị bấm Tài khoản, chọn ô Khách hàng rồi bấm Đăng ký ạ.", "on_topic": True, "answered": True}

    monkeypatch.setattr(llm, "structured", structured)
    a = client.post("/chat", json={"user_id": "web_gcache1000", "text": "Làm sao để đăng ký tài khoản khách hàng?"}).json()
    b = client.post("/chat", json={"user_id": "web_gcache2000", "text": "làm sao để đăng ký tài khoản khách hàng"}).json()
    assert not a["cache_hit"] and b["cache_hit"] and b["reply"] == a["reply"] and len(calls) == 1
