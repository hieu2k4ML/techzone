"""Luật cứng sau bước LLM của supervisor_review_node."""
from app import agents


def _state(results: dict) -> dict:
    return {"messages": [{"role": "user", "content": "Shop có cho thuê laptop không?"}],
            "router": {"intents": ["policy_faq"], "sentiment": "neutral", "wants_human": False},
            "agent_results": results, "supervisor": {"reason": "", "proactive_notes": []}, "channel_user_id": "t"}


def _rag(output) -> dict:
    return {"rag": {"draft": "Dạ em chưa có thông tin ạ.", "error": None,
                    "trace": [{"tool": "search_knowledge", "input": {"query": "thuê"}, "output": output, "is_error": False}]}}


def _llm_says_answered(monkeypatch):
    monkeypatch.setattr(agents.llm, "structured", lambda **kw: {
        "reply": "Dạ em chưa có thông tin ạ.", "escalate": False, "escalate_reason": None, "answered": True, "policy_issues": []})


def test_empty_search_forces_not_answered(monkeypatch):
    _llm_says_answered(monkeypatch)
    for out in ({"results": []}, '{"retrieval_mode": "bm25", "results": []}'):  # dict hoặc chuỗi JSON
        review = agents.supervisor_review_node(_state(_rag(out)))["review"]
        assert review["answered"] is False and "no_knowledge_found" in review["policy_issues"]
        assert review["escalate"] is False


def test_search_with_hits_keeps_answered(monkeypatch):
    _llm_says_answered(monkeypatch)
    review = agents.supervisor_review_node(_state(_rag({"results": [{"source": "a.md", "text": "x"}]})))["review"]
    assert review["answered"] is True


def test_other_agent_tool_keeps_answered(monkeypatch):
    _llm_says_answered(monkeypatch)
    results = {**_rag({"results": []}), "product": {"draft": "Giá 20tr", "error": None, "trace": [
        {"tool": "search_products", "input": {}, "output": {"items": [1]}, "is_error": False}]}}
    assert agents.supervisor_review_node(_state(results))["review"]["answered"] is True
