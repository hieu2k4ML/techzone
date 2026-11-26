"""Lớp mỏng gọi LLM. Mọi node trong graph gọi LLM qua đây, nên test chỉ cần monkeypatch 2 hàm
`structured()` và `run_tool_loop()`.

Node chỉ nói mình là vai trò gì (router | supervisor | agent | rag); file này chọn nhà cung cấp + model + mức suy nghĩ
theo cấu hình: LLM_PROVIDER=gemini (mặc định, app/gemini_llm.py) hoặc claude (Anthropic SDK bên dưới).
"""
from __future__ import annotations

import json
import logging
from functools import lru_cache
from typing import Any

import anthropic

from app.config import get_settings
from app.tools.base import Tool, ToolContext, ToolError

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMRefusal(Exception):
    pass


@lru_cache
def client() -> anthropic.Anthropic:
    key = get_settings().anthropic_api_key or None  # None: SDK tự tìm ANTHROPIC_API_KEY trong môi trường
    return anthropic.Anthropic(api_key=key, max_retries=3, timeout=120.0)


def _create(*, model: str, effort: str, system: str, messages: list[dict], max_tokens: int,
            tools: list[dict] | None = None, output_schema: dict | None = None):
    s = get_settings()
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        # Cache system prompt (ổn định giữa các lượt) để giảm chi phí/độ trễ.
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        "messages": messages,
        "output_config": {"effort": effort},
    }
    if tools:
        kwargs["tools"] = tools
    if output_schema:
        kwargs["output_config"]["format"] = {"type": "json_schema", "schema": output_schema}
    if s.enable_refusal_fallback:
        kwargs["betas"] = [FALLBACK_BETA]
        kwargs["fallbacks"] = "default"
    resp = client().beta.messages.create(**kwargs)
    if resp.stop_reason == "refusal":
        raise LLMRefusal(getattr(resp.stop_details, "category", None))
    return resp


def _text(resp) -> str:
    return "".join(b.text for b in resp.content if b.type == "text").strip()


def resolve(role: str) -> tuple[str, str, str]:
    """(provider, model, effort/thinking level) cho một vai trò. Gemini nhận cùng các mức low/medium/high làm thinkingLevel."""
    s = get_settings()
    effort = {"router": s.router_effort, "supervisor": s.supervisor_effort}.get(role, s.agent_effort)
    if role == "rag" and s.rag_llm_provider.lower() == "gemini":
        return "gemini", s.rag_model, s.rag_thinking_level
    provider = s.llm_provider.lower()
    if provider == "gemini":
        model = {"router": s.gemini_router_model, "supervisor": s.gemini_supervisor_model}.get(role) or s.gemini_model
        return "gemini", model, effort
    return "claude", s.router_model if role == "router" else s.model, effort


def structured(*, role: str, system: str, messages: list[dict], schema: dict, max_tokens: int = 4000) -> dict:
    """Gọi model và nhận về JSON đúng schema (structured outputs)."""
    provider, model, effort = resolve(role)
    if provider == "gemini":
        from app import gemini_llm
        return gemini_llm.structured(model=model, system=system, messages=messages, schema=schema,
                                     thinking_level=effort, max_tokens=max_tokens)
    resp = _create(model=model, effort=effort, system=system, messages=messages, max_tokens=max_tokens, output_schema=schema)
    return json.loads(_text(resp))


def run_tool_loop(*, role: str, system: str, messages: list[dict], tools: list[Tool],
                  ctx: ToolContext, max_steps: int, max_tokens: int = 8000) -> tuple[str, list[dict]]:
    """Vòng lặp agent: model gọi tool -> chạy tool -> trả kết quả -> lặp tới khi model trả lời xong.

    Trả về (câu trả lời cuối, trace các lần gọi tool).
    """
    provider, model, effort = resolve(role)
    if provider == "gemini":
        from app import gemini_llm
        return gemini_llm.run_tool_loop(model=model, system=system, messages=messages, tools=tools, ctx=ctx,
                                        max_steps=max_steps, thinking_level=effort, max_tokens=max_tokens)
    by_name = {t.name: t for t in tools}
    specs = [t.spec() for t in tools]
    convo = list(messages)
    trace: list[dict] = []

    for _ in range(max_steps):
        resp = _create(model=model, effort=effort, system=system, messages=convo, max_tokens=max_tokens, tools=specs)
        if resp.stop_reason == "pause_turn":
            convo.append({"role": "assistant", "content": resp.content})
            continue
        tool_uses = [b for b in resp.content if b.type == "tool_use"]
        if resp.stop_reason != "tool_use" or not tool_uses:
            return _text(resp), trace

        convo.append({"role": "assistant", "content": resp.content})
        results = []
        for tu in tool_uses:
            tool = by_name.get(tu.name)
            try:
                if tool is None:
                    raise ToolError(f"Tool {tu.name} không tồn tại.")
                output, is_error = tool.run(ctx, dict(tu.input)), False
            except ToolError as e:
                output, is_error = str(e), True
            except Exception as e:  # lỗi hệ thống: không để lộ chi tiết cho khách
                log.exception("Tool %s failed", tu.name)
                output, is_error = f"Lỗi hệ thống khi chạy {tu.name}: {type(e).__name__}", True
            trace.append({"tool": tu.name, "input": dict(tu.input), "output": output, "is_error": is_error})
            results.append({"type": "tool_result", "tool_use_id": tu.id, "content": output, "is_error": is_error})
        # Tất cả tool_result trả về trong MỘT message user
        convo.append({"role": "user", "content": results})

    return "", trace + [{"tool": "_loop", "output": "Vượt quá số bước cho phép", "is_error": True}]
