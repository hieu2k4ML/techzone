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

import httpx

from app.config import get_settings
from app.tools.base import Tool, ToolContext, ToolError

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
    """Bắt đầu đếm token cho lượt hiện tại; trả về dict được cộng dồn sau mỗi lần gọi Gemini thành công."""
    d = {"prompt": 0, "output": 0, "total": 0, "calls": 0}
    _usage.set(d)
    return d


def _count_usage(data: dict) -> None:
    d = _usage.get()
    if d is None:
        return
    um = data.get("usageMetadata") or {}
    d["prompt"] += int(um.get("promptTokenCount") or 0)
    d["output"] += int(um.get("candidatesTokenCount") or 0) + int(um.get("thoughtsTokenCount") or 0)
    d["total"] += int(um.get("totalTokenCount") or 0)
    d["calls"] += 1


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
            try:
                with httpx.Client(timeout=httpx.Timeout(s.gemini_timeout, connect=10)) as http:
                    resp = http.post(URL.format(model=m), headers={"x-goog-api-key": s.gemini_api_key}, json=body)
            except httpx.HTTPError as e:
                last = type(e).__name__
            else:
                if resp.status_code == 200:
                    if m != model:
                        log.info("Gemini: %s không phản hồi, đã dùng model dự phòng %s", model, m)
                    data = resp.json()
                    _count_usage(data)
                    return data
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
            tool = by_name.get(name)
            try:
                if tool is None:
                    raise ToolError(f"Tool {name} không tồn tại.")
                # tool của ta yêu cầu đủ mọi tham số: điền None cho tham số Gemini bỏ qua
                full_args = {k: args.get(k) for k in tool.properties}
                output, is_error = tool.run(ctx, full_args), False
            except ToolError as e:
                output, is_error = str(e), True
            except Exception as e:
                log.exception("Tool %s failed", name)
                output, is_error = f"Lỗi hệ thống khi chạy {name}: {type(e).__name__}", True
            trace.append({"tool": name, "input": args, "output": output, "is_error": is_error})
            fr = {"name": name, "response": {"error": output} if is_error else {"result": output}}
            if call.get("id"):
                fr["id"] = call["id"]
            responses.append({"functionResponse": fr})
        contents.append({"role": "user", "parts": responses})

    return "", trace + [{"tool": "_loop", "output": "Vượt quá số bước cho phép", "is_error": True}]
