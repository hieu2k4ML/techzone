"""Tracing Langfuse: cấu trúc trace của một lượt chat, liên kết theo hội thoại / turn_id, che dữ liệu nhạy cảm, không làm hỏng
luồng chat. Dùng Langfuse SDK thật với exporter trong bộ nhớ (không gửi mạng)."""
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app import gemini_llm, llm
from app.main import app
from app.observability import tracing
from app.tools.base import tool_faults

client = TestClient(app)

TYPE, INPUT, OUTPUT = "langfuse.observation.type", "langfuse.observation.input", "langfuse.observation.output"


@pytest.fixture
def spans():
    from langfuse import Langfuse
    exporter = InMemorySpanExporter()
    lf = Langfuse(public_key=f"pk-lf-test-{uuid.uuid4().hex[:8]}", secret_key="sk-lf-test", base_url="http://127.0.0.1:9",
                  span_exporter=exporter, mask=tracing._mask_hook, flush_at=1)
    tracing.use_client(lf)

    def collect():
        lf.flush()
        return {s.name: s for s in exporter.get_finished_spans()}, exporter.get_finished_spans()

    yield collect
    tracing.use_client(None)


def _router(intents, **extra):
    return {"intents": intents, "entities": {"order_id": None, "phone": None, "product_query": None, "issue_description": None},
            "sentiment": "neutral", "urgency": "normal", "wants_human": False, "confidence": 0.9, "clarifying_question": None, **extra}


def test_mask_data_redacts_secrets_and_pii():
    data = {"password": "matkhau123", "Authorization": "Bearer abc.def.ghi", "nested": {"vnp_SecureHash": "a" * 64},
            "text": "Gọi 0912345678 hoặc mail khach@example.com, key AIzaSy" + "x" * 33 + " thẻ 4111 1111 1111 1111",
            "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJDMDAxIn0.c2lnbmF0dXJlLXRlc3Q", "order": "DH10023 tổng 1500000"}
    out = tracing.mask_data(data)
    assert out["password"] == out["Authorization"] == out["nested"]["vnp_SecureHash"] == "[REDACTED]"
    s = json.dumps(out, ensure_ascii=False)
    for leaked in ("0912345678", "khach@example.com", "AIzaSy", "4111 1111", "eyJhbGci", "matkhau123"):
        assert leaked not in s
    assert "[EMAIL]" in s and "[GOOGLE_API_KEY]" in s and "[CARD_NUMBER]" in s and "[JWT]" in s
    assert out["order"] == "DH10023 tổng 1500000"  # mã đơn, số tiền giữ nguyên để debug


def test_mask_truncates_long_text(monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "langfuse_max_field_chars", 50)
    assert tracing.mask_text("a" * 120).endswith("[cắt 70 ký tự]")


def test_disabled_tracing_is_noop():
    assert tracing.get_client() is None  # conftest để trống key
    with tracing.observe("x") as o:
        o.update(output="y")
    assert tracing.trace_url("turn_1") is None


def test_chat_turn_trace_structure(spans, monkeypatch):
    def structured(*, role, **kw):
        if role == "router":
            gemini_llm.add_usage("gemini-test", 100, 20)
            return _router(["order_status"], entities={"order_id": "DH1001", "phone": "0912345678", "product_query": None,
                                                       "issue_description": None})
        gemini_llm.add_usage("gemini-test", 50, 10)
        return {"reply": "Đơn DH1001 đang giao ạ.", "escalate": False, "escalate_reason": None, "answered": True, "policy_issues": []}

    def run_tool_loop(*, role, tools, ctx, **kw):
        by_name = {t.name: t for t in tools}
        out, err = __import__("app.tools.base", fromlist=["execute"]).execute(by_name, ctx, "get_order", {"order_id": "DH1001", "phone": "0912345678"})
        return "Đơn DH1001 đang giao", [{"tool": "get_order", "input": {}, "output": out, "is_error": err}]

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", run_tool_loop)
    user = f"web_obs0000000{uuid.uuid4().hex[:6]}"
    r = client.post("/chat", json={"user_id": user, "text": "Đơn DH1001 của tôi, sđt 0912345678"}).json()
    by_name, all_spans = spans()

    root = by_name["chat_turn"]
    turn_id = r["turn_id"]
    assert format(root.context.trace_id, "032x") == tracing.trace_id_for(turn_id)  # trace_id suy ra từ turn_id
    assert all(s.context.trace_id == root.context.trace_id for s in all_spans)  # mọi span cùng một trace
    # liên kết: mọi span mang session (hội thoại) và turn_id (request) để lọc / gom trong Langfuse
    assert all(s.attributes["session.id"] == user for s in all_spans)
    assert all(json.loads(s.attributes["langfuse.trace.metadata.turn_id"]) == turn_id for s in all_spans)
    for node in ("node.cache_lookup", "node.router", "node.supervisor_plan", "node.order_agent", "node.supervisor_review", "node.finalize"):
        assert node in by_name, node
        assert by_name[node].parent.span_id == root.context.span_id
    tool = by_name["tool.get_order"]
    assert tool.attributes[TYPE] == "tool" and tool.parent.span_id == by_name["node.order_agent"].context.span_id
    # SĐT của khách không đi ra ngoài ở bất kỳ span nào
    dump = json.dumps([dict(s.attributes) for s in all_spans], ensure_ascii=False, default=str)
    assert "0912345678" not in dump
    router_out = json.loads(by_name["node.router"].attributes[OUTPUT])
    assert router_out["intents"] == ["order_status"]
    out = json.loads(root.attributes[OUTPUT])
    assert out["reply"] == r["reply"]


def test_tool_fault_injection_and_error_level(spans):
    from app.tools.base import Tool, ToolContext, execute
    t = Tool("get_x", "x", {}, lambda ctx: {"ok": True})
    token = tool_faults.set({"get_x": "timeout"})
    try:
        out, err = execute({"get_x": t}, ToolContext(), "get_x", {})
    finally:
        tool_faults.reset(token)
    assert err and "ToolTimeout" in out
    assert execute({"get_x": t}, ToolContext(), "get_x", {}) == ('{"ok": true}', False)  # ngoài ngữ cảnh case: chạy thường
    by_name, all_spans = spans()
    levels = [s.attributes.get("langfuse.observation.level") for s in all_spans if s.name == "tool.get_x"]
    assert levels.count("ERROR") == 1


def test_generation_records_model_usage_and_cost(spans, monkeypatch):
    from app.config import get_settings

    class Resp:
        status_code = 200

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}],
                    "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 200, "totalTokenCount": 1200}}

    class FakeHttp:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def post(self, *a, **k): return Resp()

    monkeypatch.setattr(get_settings(), "gemini_api_key", "AIza-test-key")
    monkeypatch.setattr(get_settings(), "model_prices_json", '{"default": [1.0, 2.0]}')
    monkeypatch.setattr(gemini_llm.httpx, "Client", FakeHttp)
    with tracing.role("router"):
        assert gemini_llm.structured(model="gemini-x", system="sys", messages=[{"role": "user", "content": "hi"}],
                                     schema={"type": "object", "properties": {"ok": {"type": "boolean"}}}) == {"ok": True}
    by_name, _ = spans()
    g = by_name["llm.router"]
    assert g.attributes[TYPE] == "generation" and g.attributes["langfuse.observation.model.name"] == "gemini-x"
    assert json.loads(g.attributes["langfuse.observation.usage_details"]) == {"input": 1000, "output": 200, "total": 1200}
    assert json.loads(g.attributes["langfuse.observation.cost_details"])["total"] == pytest.approx(0.0014)
    assert "AIza-test-key" not in json.dumps(dict(g.attributes), default=str)


def test_langfuse_failure_does_not_break_chat(monkeypatch):
    class Broken:
        def start_as_current_observation(self, **kw):
            raise RuntimeError("langfuse down")

    tracing.use_client(Broken())
    try:
        monkeypatch.setattr(llm, "structured", lambda *, role, **kw: _router(["greeting"]) if role == "router" else
                            {"reply": "Chào anh/chị", "escalate": False, "escalate_reason": None, "answered": True, "policy_issues": []})
        monkeypatch.setattr(llm, "run_tool_loop", lambda **kw: ("draft", []))
        r = client.post("/chat", json={"user_id": f"web_brk0000000{uuid.uuid4().hex[:6]}", "text": "Phí ship bao nhiêu?"})
        assert r.status_code == 200 and r.json()["reply"]
    finally:
        tracing.use_client(None)
