"""Test RAG Agent chạy bằng Gemini, với API giả (không gọi mạng)."""
import copy

from app import gemini_llm, llm
from app.config import get_settings
from app.graph import build_graph, chat
from app.tools import RAG_TOOLS, ToolContext


def test_schema_conversion():
    decl = gemini_llm.tool_declarations(RAG_TOOLS)[0]["functionDeclarations"][0]
    params = decl["parameters"]
    assert "additionalProperties" not in params
    assert params["properties"]["doc_type"] == {"type": "string", "nullable": True, "description": params["properties"]["doc_type"]["description"],
                                                "enum": ["policy", "troubleshooting"]}
    assert params["required"] == ["query"]  # trường nullable không bắt buộc


def test_tool_loop_echoes_thought_signature(monkeypatch):
    sent = []
    model_turn = {"role": "model", "parts": [{"functionCall": {"id": "call-1", "name": "search_knowledge", "args": {"query": "phí giao hàng"}},
                                             "thoughtSignature": "SIG-A"}]}
    replies = [
        {"candidates": [{"content": model_turn}]},
        {"candidates": [{"content": {"role": "model", "parts": [{"text": "suy nghĩ", "thought": True}, {"text": "Miễn phí giao hàng cho đơn từ 1.000.000đ."}]}}]},
    ]

    def fake_post(model, body):
        sent.append(copy.deepcopy(body))
        return replies[len(sent) - 1]

    monkeypatch.setattr(gemini_llm, "_post", fake_post)
    text, trace = gemini_llm.run_tool_loop(model="gemini-3.5-flash-lite", system="sys", messages=[{"role": "user", "content": "phí ship?"}],
                                           tools=RAG_TOOLS, ctx=ToolContext(), max_steps=4)
    assert text == "Miễn phí giao hàng cho đơn từ 1.000.000đ."
    assert trace[0]["tool"] == "search_knowledge" and not trace[0]["is_error"]
    second = sent[1]["contents"]
    assert second[1] == model_turn  # gửi lại nguyên vẹn, kể cả thoughtSignature
    fr = second[2]["parts"][0]["functionResponse"]
    assert second[2]["role"] == "user" and fr["id"] == "call-1" and fr["name"] == "search_knowledge" and "result" in fr["response"]
    assert sent[0]["systemInstruction"]["parts"][0]["text"] == "sys"
    assert sent[0]["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "low"


def test_agents_pass_roles(monkeypatch):
    """Node chỉ báo vai trò; llm.resolve chọn nhà cung cấp/model."""
    roles = []

    def structured(*, role, system, **kw):
        roles.append(role)
        if role == "router":
            return {"intents": ["policy_faq", "order_status"], "entities": {"order_id": None, "phone": None, "product_query": None,
                    "issue_description": None}, "sentiment": "neutral", "urgency": "low", "wants_human": False, "confidence": 0.9,
                    "clarifying_question": None}
        return {"reply": "ok", "escalate": False, "escalate_reason": None, "policy_issues": []}

    def run_tool_loop(*, role, **kw):
        roles.append(role)
        return "draft", []

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", run_tool_loop)
    chat("cus_C003", "Trả góp 0% cần gì? đơn của tôi sao rồi", graph=build_graph(), customer_id="C003")
    assert roles == ["router", "agent", "rag", "supervisor"]


def test_resolve_models(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "llm_provider", "gemini")
    monkeypatch.setattr(s, "rag_llm_provider", "gemini")
    assert llm.resolve("router") == ("gemini", s.gemini_router_model, s.router_effort)
    assert llm.resolve("agent") == ("gemini", s.gemini_model, s.agent_effort)
    assert llm.resolve("supervisor") == ("gemini", s.gemini_supervisor_model, s.supervisor_effort)
    monkeypatch.setattr(s, "gemini_supervisor_model", "")  # để trống -> dùng GEMINI_MODEL
    assert llm.resolve("supervisor")[1] == s.gemini_model
    assert llm.resolve("rag") == ("gemini", s.rag_model, s.rag_thinking_level)
    monkeypatch.setattr(s, "llm_provider", "claude")
    monkeypatch.setattr(s, "rag_llm_provider", "claude")
    assert llm.resolve("router")[:2] == ("claude", s.router_model)
    assert llm.resolve("rag")[:2] == ("claude", s.model)


def test_gemini_structured(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "llm_provider", "gemini")
    sent = []

    def fake_post(model, body):
        sent.append((model, body))
        return {"candidates": [{"content": {"role": "model", "parts": [{"text": "nghĩ", "thought": True},
                                                                       {"text": '{"reply": "Dạ", "escalate": false}'}]}}]}

    monkeypatch.setattr(gemini_llm, "_post", fake_post)
    schema = {"type": "object", "additionalProperties": False, "required": ["reply", "escalate", "reason"],
              "properties": {"reply": {"type": "string"}, "escalate": {"type": "boolean"}, "reason": {"type": ["string", "null"]}}}
    out = llm.structured(role="supervisor", system="sys", messages=[{"role": "user", "content": "x"}], schema=schema)
    assert out == {"reply": "Dạ", "escalate": False}
    model, body = sent[0]
    cfg = body["generationConfig"]
    assert model == s.gemini_supervisor_model and cfg["responseMimeType"] == "application/json"
    assert "additionalProperties" not in cfg["responseSchema"] and cfg["responseSchema"]["required"] == ["reply", "escalate"]
    assert cfg["thinkingConfig"]["thinkingLevel"] == s.supervisor_effort


def test_gemini_retries_then_falls_back(monkeypatch):
    import httpx

    calls = []

    def handler(request):
        model = request.url.path.split("/models/")[1].split(":")[0]
        calls.append(model)
        if model == "chinh":
            return httpx.Response(503, json={"error": {"message": "high demand"}})
        return httpx.Response(200, json={"candidates": []})

    real_client = httpx.Client
    monkeypatch.setattr(gemini_llm.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(gemini_llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(get_settings(), "gemini_api_key", "k")
    monkeypatch.setattr(get_settings(), "gemini_fallback_models", "du-phong")
    assert gemini_llm._post("chinh", {}) == {"candidates": []}
    assert calls == ["chinh", "chinh", "du-phong"]  # thử lại 1 lần rồi chuyển model dự phòng


def test_gemini_bad_request_not_retried(monkeypatch):
    import httpx
    import pytest

    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(400, json={"error": {"message": "bad schema"}})

    real_client = httpx.Client
    monkeypatch.setattr(gemini_llm.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(get_settings(), "gemini_api_key", "k")
    with pytest.raises(gemini_llm.GeminiError, match="400"):
        gemini_llm._post("m", {})
    assert len(calls) == 1


def test_gemini_daily_quota_cools_model_down(monkeypatch):
    """Hết quota ngày: không thử lại model đó (kể cả ở lượt chat sau) tới khi hết retryDelay; hết cả thì báo lỗi ngay."""
    import httpx
    import pytest

    calls = []
    quota = {"error": {"code": 429, "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
         "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "25000s"}]}}

    def handler(request):
        model = request.url.path.split("/models/")[1].split(":")[0]
        calls.append(model)
        return httpx.Response(429, json=quota) if model in exhausted else httpx.Response(200, json={"candidates": []})

    exhausted = {"q-chinh"}
    real_client = httpx.Client
    monkeypatch.setattr(gemini_llm.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(gemini_llm.time, "sleep", lambda s: pytest.fail("không được chờ khi hết quota ngày"))
    monkeypatch.setattr(gemini_llm, "_cooldown", {})
    monkeypatch.setattr(get_settings(), "gemini_api_key", "k")
    monkeypatch.setattr(get_settings(), "gemini_fallback_models", "q-du-phong")
    monkeypatch.setattr(get_settings(), "gemini_model", "q-chinh")  # model chính = dự phòng cuối, đã có trong chuỗi

    assert gemini_llm._post("q-chinh", {}) == {"candidates": []}
    assert calls == ["q-chinh", "q-du-phong"]                 # không thử lại model hết quota
    assert 24000 < gemini_llm.cooling_down()["q-chinh"] <= 25000
    calls.clear()
    gemini_llm._post("q-chinh", {})
    assert calls == ["q-du-phong"]                            # lượt sau bỏ qua luôn model hết quota

    exhausted.add("q-du-phong")
    calls.clear()
    with pytest.raises(gemini_llm.GeminiError):
        gemini_llm._post("q-chinh", {})
    calls.clear()
    with pytest.raises(gemini_llm.GeminiError, match="hết quota"):
        gemini_llm._post("q-chinh", {})
    assert calls == []                                        # cả hai đều hết: báo lỗi ngay, không gọi API


def test_gemini_short_rate_limit_still_retries(monkeypatch):
    """429 theo phút (retryDelay ngắn) là quá tải tạm thời: vẫn thử lại như cũ, không tạm ngưng model."""
    import httpx

    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, json={"error": {"details": [{"retryDelay": "20s"}]}})
        return httpx.Response(200, json={"candidates": []})

    real_client = httpx.Client
    monkeypatch.setattr(gemini_llm.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(gemini_llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(gemini_llm, "_cooldown", {})
    monkeypatch.setattr(get_settings(), "gemini_api_key", "k")
    monkeypatch.setattr(get_settings(), "gemini_fallback_models", "")
    assert gemini_llm._post("r-chinh", {}) == {"candidates": []}
    assert len(calls) == 2 and gemini_llm.cooling_down() == {}


def test_candidates_main_model_is_last_fallback(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "gemini_model", "chinh")
    monkeypatch.setattr(s, "gemini_fallback_models", "du-phong")
    assert gemini_llm._candidates("chinh") == ["chinh", "du-phong"]
    # Supervisor dùng đúng model dự phòng -> vẫn còn model chính để chuyển sang
    assert gemini_llm._candidates("du-phong") == ["du-phong", "chinh"]
    monkeypatch.setattr(s, "gemini_fallback_models", "")  # tắt dự phòng (eval) -> chỉ model được chọn
    assert gemini_llm._candidates("du-phong") == ["du-phong"]
