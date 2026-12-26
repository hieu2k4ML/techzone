"""Gọi Gemini qua REST generateContent: structured output (Router, Supervisor) và vòng lặp gọi tool (các agent).

Lưu ý với Gemini 3.x: khi gọi tool nhiều lượt phải gửi lại NGUYÊN VẸN content của model
(kể cả trường thoughtSignature), nếu không API trả lỗi 4xx. Code dưới đây append nguyên content trả về.
"""
from __future__ import annotations

import copy
import json
import time
import logging

import contextvars
from typing import Any

import httpx

from app.config import get_settings
from app.observability import pricing, tracing
from app.tools.base import Tool, ToolContext
from app.tools.base import execute as execute_tool

log = logging.getLogger(__name__)
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class GeminiError(Exception):
    pass


def to_gemini_schema(schema: dict) -> dict:
    """Chuyển JSON Schema (dạng strict của Claude) sang tập con OpenAPI mà Gemini chấp nhận."""
    s = copy.deepcopy(schema)
    s.pop("additionalProperties", None)
    t = s.get("type")
    if isinstance(t, list):
        non_null = [x for x in t if x != "null"]
        s["type"] = non_null[0] if non_null else "string"
        if "null" in t:
            s["nullable"] = True
    if "enum" in s:
        s["enum"] = [e for e in s["enum"] if e is not None]
    if "properties" in s:
        s["properties"] = {k: to_gemini_schema(v) for k, v in s["properties"].items()}
        # Gemini: trường nullable không cần bắt buộc
        s["required"] = [k for k in s.get("required", []) if not s["properties"][k].get("nullable")]
    if "items" in s:
        s["items"] = to_gemini_schema(s["items"])
    return s


def tool_declarations(tools: list[Tool]) -> list[dict]:
    decls = []
    for t in tools:
        spec = t.spec()
        decls.append({"name": spec["name"], "description": spec["description"], "parameters": to_gemini_schema(spec["input_schema"])})
    return [{"functionDeclarations": decls}]


RETRY_STATUS = {429, 500, 502, 503, 504}


def _candidates(model: str) -> list[str]:
    s = get_settings()
    fallbacks = [m.strip() for m in s.gemini_fallback_models.split(",") if m.strip()]
    if fallbacks:  # model chính cũng là dự phòng cuối, kể cả khi vai trò (vd. Supervisor) dùng đúng model dự phòng
        fallbacks.append(s.gemini_model)
    return list(dict.fromkeys([model] + fallbacks))


# Model hết quota (gói miễn phí tính theo ngày, riêng từng model): nhớ tới khi Google cho gọi lại, không gửi request thừa.
# Không có cái này, mỗi lượt chat thử lại từng model đã hết quota (kèm thời gian chờ) rồi mới trả câu dự phòng.
LONG_QUOTA_SECONDS = 120.0
_cooldown: dict[str, float] = {}   # model -> time.monotonic() lúc được gọi lại


def _quota_delay(resp: httpx.Response) -> float | None:
    """Số giây phải chờ nếu 429 là hết quota dài (theo ngày / retryDelay lớn); None nếu chỉ là quá tải tạm thời."""
    try:
        details = resp.json()["error"].get("details", [])
    except (ValueError, KeyError, AttributeError):
        return None
    delay, per_day = None, False
    for d in details:
        if "retryDelay" in d:
            try:
                delay = float(str(d["retryDelay"]).rstrip("s"))
            except ValueError:
                pass
        for v in d.get("violations", []) or []:
            per_day |= "PerDay" in str(v.get("quotaId", ""))
    if per_day:
        return delay or 3600.0
    return delay if delay and delay >= LONG_QUOTA_SECONDS else None


def cooling_down() -> dict[str, int]:
    """Model đang tạm ngưng vì hết quota -> số giây còn lại (dùng cho /health và test)."""
    now = time.monotonic()
    return {m: int(t - now) for m, t in _cooldown.items() if t > now}


_usage: contextvars.ContextVar[dict | None] = contextvars.ContextVar("gemini_usage", default=None)


def start_usage() -> dict:
    """Bắt đầu đếm token cho lượt hiện tại; trả về dict được cộng dồn sau mỗi lần gọi LLM thành công
    (tổng + theo model + theo vai trò, kèm chi phí ước tính USD)."""
    d = {"prompt": 0, "output": 0, "total": 0, "calls": 0, "cost_usd": 0.0, "by_model": {}, "by_role": {}}
    _usage.set(d)
    return d


def add_usage(model: str, prompt: int, output: int, total: int | None = None) -> dict[str, float]:
    """Cộng token của một lần gọi vào lượt hiện tại (Gemini và Claude dùng chung). Trả về chi phí ước tính của lần gọi."""
    cost = pricing.cost_usd(model, prompt, output)
    d = _usage.get()
    if d is None:
        return cost
    total = total if total is not None else prompt + output
    d["prompt"] += prompt
    d["output"] += output
    d["total"] += total
    d["calls"] += 1
    d["cost_usd"] = round(d["cost_usd"] + cost["total"], 8)
    for key, name in (("by_model", model), ("by_role", tracing.current_role.get())):
        b = d[key].setdefault(name, {"calls": 0, "tokens": 0, "cost_usd": 0.0})
        b["calls"] += 1
        b["tokens"] += total
        b["cost_usd"] = round(b["cost_usd"] + cost["total"], 8)
    return cost


def _count_usage(data: dict, model: str = "unknown") -> dict[str, float]:
    return add_usage(model, *_usage_of(data))


def _usage_of(data: dict) -> tuple[int, int, int]:
    um = data.get("usageMetadata") or {}
    prompt = int(um.get("promptTokenCount") or 0)
    output = int(um.get("candidatesTokenCount") or 0) + int(um.get("thoughtsTokenCount") or 0)
    return prompt, output, int(um.get("totalTokenCount") or 0) or prompt + output


def _trace_parts(parts: list[dict]) -> list:
    out = []
    for p in parts:
        if p.get("thought"):
            continue
        if "text" in p:
            out.append(p["text"])
        elif "functionCall" in p:
            out.append({"function_call": p["functionCall"].get("name"), "args": p["functionCall"].get("args")})
        elif "functionResponse" in p:
            out.append({"function_response": p["functionResponse"].get("name"), "response": p["functionResponse"].get("response")})
        elif "inlineData" in p:  # ảnh / video bằng chứng: KHÔNG đưa nội dung file vào trace
            out.append({"media": (p["inlineData"].get("mimeType") or "?"), "omitted": True})
    return out


def _trace_input(body: dict) -> dict:
    system = "".join(p.get("text", "") for p in (body.get("systemInstruction") or {}).get("parts", []))
    return {"system": system, "messages": [{"role": c.get("role"), "parts": _trace_parts(c.get("parts") or [])} for c in body.get("contents") or []],
            "tools": [f["name"] for t in body.get("tools") or [] for f in t.get("functionDeclarations") or []] or None}


def _trace_params(body: dict) -> dict:
    gc = body.get("generationConfig") or {}
    return {"max_output_tokens": gc.get("maxOutputTokens"), "thinking_level": (gc.get("thinkingConfig") or {}).get("thinkingLevel"),
            "json_schema": "responseSchema" in gc}


def _trace_output(data: dict) -> Any:
    cands = data.get("candidates") or []
    if not cands:
        return {"blocked": (data.get("promptFeedback") or {}).get("blockReason")}
    parts = _trace_parts((cands[0].get("content") or {}).get("parts") or [])
    return parts[0] if len(parts) == 1 else parts


def _post(model: str, body: dict, retries: int = 1) -> dict:
    """Gọi generateContent. Lỗi tạm thời (429, 5xx, treo quá GEMINI_TIMEOUT) thì thử lại, rồi chuyển sang model dự phòng
    (GEMINI_FALLBACK_MODELS) - model lớn của Google hay quá tải giờ cao điểm. Lỗi do request (400, 403...) báo ngay."""
    s = get_settings()
    if not s.gemini_api_key:
        raise GeminiError("Chưa đặt GEMINI_API_KEY")
    last = ""
    now = time.monotonic()
    tried = [m for m in _candidates(model) if _cooldown.get(m, 0) <= now]
    if not tried:
        wait = min(_cooldown[m] for m in _candidates(model)) - now
        raise GeminiError(f"Tất cả model Gemini ({', '.join(_candidates(model))}) đang hết quota, gọi lại được sau ~{wait / 60:.0f} phút")
    for m in tried:
        delay = 1.5
        for attempt in range(retries + 1):
            # Mỗi lần gọi (kể cả thử lại / model dự phòng) là một generation trong trace
            with tracing.observe(f"llm.{tracing.current_role.get()}", as_type="generation", model=m, input=_trace_input(body),
                                 model_parameters=_trace_params(body),
                                 metadata={"requested_model": model, "attempt": attempt + 1, "fallback": m != model}) as gen:
                try:
                    with httpx.Client(timeout=httpx.Timeout(s.gemini_timeout, connect=10)) as http:
                        resp = http.post(URL.format(model=m), headers={"x-goog-api-key": s.gemini_api_key}, json=body)
                except httpx.HTTPError as e:
                    last = type(e).__name__
                    gen.update(level="ERROR", status_message=last)
                else:
                    if resp.status_code == 200:
                        if m != model:
                            log.info("Gemini: %s không phản hồi, đã dùng model dự phòng %s", model, m)
                        data = resp.json()
                        prompt, output, total = _usage_of(data)
                        cost = add_usage(m, prompt, output, total)
                        redact = tracing.current_role.get() in tracing.REDACT_OUTPUT_ROLES  # vd. nội dung đọc từ hoá đơn của khách
                        gen.update(output="[đã lược]" if redact else _trace_output(data),
                                   usage_details={"input": prompt, "output": output, "total": total},
                                   cost_details=cost)
                        return data
                    gen.update(level="ERROR", status_message=f"HTTP {resp.status_code}: {resp.text[:300]}")
                    if resp.status_code not in RETRY_STATUS:
                        raise GeminiError(f"Gemini API lỗi {resp.status_code} ({m}): {resp.text[:500]}")
                    last = f"HTTP {resp.status_code}: {resp.text[:200]}"
                    quota = _quota_delay(resp) if resp.status_code == 429 else None
                    if quota:
                        _cooldown[m] = time.monotonic() + quota
                        log.warning("Gemini (%s) hết quota, tạm bỏ qua model này %.0f phút", m, quota / 60)
                        break  # thử lại vô ích: sang model dự phòng ngay
            log.warning("Gemini (%s) lỗi tạm thời [%s] (lần %d)", m, last, attempt + 1)
            if attempt < retries:
                time.sleep(delay)
                delay *= 2
    raise GeminiError(f"Gemini không phản hồi (đã thử {', '.join(tried)}): {last}")


def _first_content(data: dict) -> dict:
    cands = data.get("candidates") or []
    if not cands or "content" not in cands[0]:
        reason = (data.get("promptFeedback") or {}).get("blockReason") or (cands[0].get("finishReason") if cands else "no_candidates")
        raise GeminiError(f"Gemini không trả nội dung: {reason}")
    return cands[0]["content"]


def _text(content: dict) -> str:
    return "".join(p.get("text", "") for p in content.get("parts", []) if not p.get("thought")).strip()


def structured(*, model: str, system: str, messages: list[dict], schema: dict, thinking_level: str = "low",
               max_tokens: int = 4000) -> dict:
    """Gọi Gemini và nhận JSON đúng schema (responseMimeType=application/json + responseSchema)."""
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user" if m["role"] == "user" else "model", "parts": [{"text": m["content"]}]} for m in messages],
        "generationConfig": {
            "maxOutputTokens": max_tokens,
            "responseMimeType": "application/json",
            "responseSchema": to_gemini_schema(schema),
            "thinkingConfig": {"thinkingLevel": thinking_level},
        },
    }
    text = _text(_first_content(_post(model, body)))
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise GeminiError(f"Gemini trả JSON không hợp lệ: {text[:200]}") from e


def structured_parts(*, model: str, system: str, parts: list[dict], schema: dict, thinking_level: str = "low",
                     max_tokens: int = 4000) -> dict:
    """Như structured() nhưng nội dung gồm nhiều phần (chữ + ảnh inlineData) trong một lượt user: dùng cho phân tích ảnh."""
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"maxOutputTokens": max_tokens, "responseMimeType": "application/json",
                             "responseSchema": to_gemini_schema(schema), "thinkingConfig": {"thinkingLevel": thinking_level}},
    }
    text = _text(_first_content(_post(model, body)))
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise GeminiError(f"Gemini trả JSON không hợp lệ: {text[:200]}") from e


def run_tool_loop(*, model: str, system: str, messages: list[dict], tools: list[Tool], ctx: ToolContext,
                  max_steps: int, thinking_level: str = "low", max_tokens: int = 8000) -> tuple[str, list[dict]]:
    by_name = {t.name: t for t in tools}
    contents = [{"role": "user" if m["role"] == "user" else "model", "parts": [{"text": m["content"]}]} for m in messages]
    base = {
        "systemInstruction": {"parts": [{"text": system}]},
        "tools": tool_declarations(tools),
        "generationConfig": {"maxOutputTokens": max_tokens, "thinkingConfig": {"thinkingLevel": thinking_level}},
    }
    trace: list[dict] = []

    for _ in range(max_steps):
        content = _first_content(_post(model, {**base, "contents": contents}))
        parts = content.get("parts", [])
        calls = [p["functionCall"] for p in parts if "functionCall" in p]
        if not calls:
            return _text(content), trace

        contents.append(content)  # giữ nguyên (thoughtSignature)
        responses = []
        for call in calls:
            name, args = call["name"], call.get("args") or {}
            output, is_error = execute_tool(by_name, ctx, name, args, fill_missing=True)
            trace.append({"tool": name, "input": args, "output": output, "is_error": is_error})
            fr = {"name": name, "response": {"error": output} if is_error else {"result": output}}
            if call.get("id"):
                fr["id"] = call["id"]
            responses.append({"functionResponse": fr})
        contents.append({"role": "user", "parts": responses})

    return "", trace + [{"tool": "_loop", "output": "Vượt quá số bước cho phép", "is_error": True}]
