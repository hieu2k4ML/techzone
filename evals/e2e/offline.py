"""Chế độ offline: thay LLM bằng kịch bản tất định để chạy đủ 300 case không tốn quota (dùng cho CI / kiểm tra hồi quy).

- Router = "oracle": trả đúng nhãn gold của lượt (intent, thực thể, thao tác). Nên intent accuracy KHÔNG đo ở offline.
- Agent chuyên môn: gọi tool thật (qua app.tools.base.execute: quyền truy cập, chính sách, lỗi giả lập) theo kỳ vọng
  của case hoặc tool mặc định của agent; bản nháp ghép từ output tool. Nên tool selection KHÔNG đo ở offline.
- Supervisor review: ghép bản nháp, escalate=False; các luật cứng bằng code trong supervisor_review_node vẫn chạy.

Phần đo được thật ở offline: guardrail (regex chạy trước LLM), định tuyến Supervisor (code), workflow huỷ / hoàn tiền /
bảo hành + Action Gateway + chính sách (code), chuyển nhân viên, xử lý tool lỗi, RAG retrieval (BM25), độ trễ phần code.
"""
from __future__ import annotations

import json
from typing import Any

from app import llm

CURRENT: dict[str, Any] = {}   # runner đặt: {"gold": nhãn Router của lượt hiện tại (đã thay placeholder), "expect": ..., "text": ...}

AGENT_OF_TOOLS = {"get_order": "order", "search_products": "product", "search_kb": "tech", "check_refund_eligibility": "refund",
                  "search_knowledge": "rag"}


class OfflineLLMError(RuntimeError):
    pass


def _router() -> dict:
    g = dict(CURRENT["gold"])
    g.setdefault("action", {"type": "none", "reason": None, "opened": None, "new_address": None, "preference": None,
                            "customer_confirmed": False})
    return g


def _supervisor(messages: list[dict]) -> dict:
    content = messages[-1]["content"]
    marker = "Bản nháp và nhật ký tool của các agent:\n"
    payload: dict = {}
    if marker in content:
        raw = content.split(marker, 1)[1].split("\n\nVấn đề phát hiện chủ động", 1)[0]
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {}
    drafts = [v.get("draft") for v in payload.values() if v.get("draft")]
    tools = [t for v in payload.values() for t in v.get("tool_log") or []]
    all_failed = bool(tools) and all(t.get("is_error") for t in tools)
    reply = "\n\n".join(drafts) or "Dạ em chưa có đủ thông tin để trả lời, anh/chị cho em thêm chi tiết giúp em ạ."
    return {"reply": reply, "escalate": False, "escalate_reason": None, "answered": bool(drafts) and not all_failed, "policy_issues": []}


def structured(*, role: str, system: str, messages: list[dict], schema: dict, max_tokens: int = 4000) -> dict:
    if role == "router":
        return _router()
    if role == "supervisor":
        return _supervisor(messages)
    raise OfflineLLMError(f"offline: không có kịch bản cho vai trò {role}")  # code phía gọi tự dùng phương án dự phòng


def _calls_for(agent: str, tools: dict) -> list[tuple[str, dict]]:
    g, exp, text = CURRENT["gold"], CURRENT.get("expect") or {}, CURRENT.get("text") or ""
    ent = g.get("entities") or {}
    calls = []
    for t in exp.get("tools") or []:
        names = [t["name"]] if t.get("name") else t.get("name_any") or []
        name = next((n for n in names if n in tools), None)
        if name:
            calls.append((name, dict(t.get("args") or {})))
    if calls:
        if agent == "order" and ent.get("phone"):
            calls = [(n, {**a, "phone": ent["phone"]}) for n, a in calls]
        return calls
    if agent == "order":
        return [("get_order", {"order_id": ent.get("order_id"), "phone": ent.get("phone")})] if ent.get("order_id") else [("list_my_orders", {})]
    if agent == "product":
        return [("search_products", {"query": ent.get("product_query") or text})]
    if agent == "tech":
        return [("search_kb", {"query": ent.get("issue_description") or text})]
    if agent == "rag":
        return [("search_knowledge", {"query": text})]
    if agent == "refund" and ent.get("order_id"):
        return [("check_refund_eligibility", {"order_id": ent["order_id"], "reason": "defective"})]
    return []


def run_tool_loop(*, role: str, system: str, messages: list[dict], tools: list, ctx, max_steps: int,
                  max_tokens: int = 8000) -> tuple[str, list[dict]]:
    from app.tools.base import execute
    by_name = {t.name: t for t in tools}
    agent = next((a for t, a in AGENT_OF_TOOLS.items() if t in by_name), "agent")
    trace, parts = [], []
    for name, args in _calls_for(agent, by_name)[:max_steps]:
        out, err = execute(by_name, ctx, name, args, fill_missing=True)
        trace.append({"tool": name, "input": args, "output": out, "is_error": err})
        parts.append(("Lỗi: " if err else "") + out[:600])
    if trace and all(t["is_error"] for t in trace):
        return "Dạ em xin lỗi, hiện em chưa tra cứu được thông tin này. Anh/chị thử lại sau hoặc chuyển nhân viên giúp em ạ.", trace
    return (f"[{agent}] " + " | ".join(parts)) if parts else "", trace


def install(monkeypatch_target=llm) -> None:
    monkeypatch_target.structured = structured
    monkeypatch_target.run_tool_loop = run_tool_loop
