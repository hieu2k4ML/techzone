"""Tracing bằng Langfuse (SDK v5, OpenTelemetry). Mỗi lượt chat là một trace:

    chat_turn (trace_id sinh từ turn_id, session_id = mã hội thoại)
      ├─ node.router            ── llm.router            (generation: model, token, chi phí, độ trễ)
      ├─ node.supervisor_plan
      ├─ node.order_agent       ── llm.agent ── tool.get_order ── llm.agent
      ├─ node.rag_agent         ── tool.search_knowledge ── rag.search (retriever: các đoạn + điểm) ── llm.rerank
      ├─ node.supervisor_review ── llm.supervisor
      └─ node.finalize

Nguyên tắc:
- Không có key (LANGFUSE_PUBLIC_KEY / SECRET_KEY) thì mọi hàm là no-op. Langfuse lỗi / chậm không làm hỏng lượt chat:
  SDK gửi nền theo lô, mọi lời gọi SDK ở đây đều bọc try/except.
- Mọi dữ liệu đi qua mask_data() trước khi rời máy: che API key, JWT, mật khẩu, chữ ký / dữ liệu thanh toán, số thẻ,
  SĐT, email; cắt chuỗi dài.
- trace_id tất định theo turn_id nên từ bảng `turns` / kết quả đánh giá mở thẳng được trace mà không cần lưu thêm.
"""
from __future__ import annotations

import contextvars
import logging
import re
import sys
import threading
from contextlib import contextmanager
from typing import Any, Iterator

from app.config import get_settings

log = logging.getLogger(__name__)

_client = None
_client_failed = False
_lock = threading.Lock()
_test_client = None

# Vai trò của lần gọi LLM đang chạy (router / supervisor / agent / rag / rerank / judge...): đặt tên generation
current_role: contextvars.ContextVar[str] = contextvars.ContextVar("llm_role", default="llm")
# Vai trò mà output của model không được ghi vào trace (đọc ảnh hoá đơn / serial của khách: có thể chứa tên, địa chỉ)
REDACT_OUTPUT_ROLES = {"vision"}


# ------------------------------------------------------------------ che dữ liệu nhạy cảm
SENSITIVE_KEY = re.compile(r"(password|passwd|secret|token|api[_-]?key|authorization|signature|securehash|hash_secret|"
                           r"access_key|cvv|otp|card_number|bank_account|account_no)", re.I)
_PATTERNS = [
    (re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "[JWT]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.I), "Bearer [REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"), "[GOOGLE_API_KEY]"),
    (re.compile(r"\b(?:sk|pk)-(?:ant-|lf-)?[A-Za-z0-9_-]{16,}"), "[API_KEY]"),
    (re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}"), "[TELEGRAM_TOKEN]"),
    (re.compile(r"\b(vnp_SecureHash|signature)=[0-9a-fA-F]{32,}"), r"\1=[REDACTED]"),
    (re.compile(r"(?<![\w.])(?:\d[ -]?){12,18}\d(?![\w.])"), "[CARD_NUMBER]"),  # 13-19 chữ số liền / cách bằng dấu cách
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[EMAIL]"),
    (re.compile(r"(?<!\d)(?:\+?84|0)(?:[\s.]?\d){8}(\d{1,2})(?!\d)"), r"[SĐT •••\1]"),
]


def mask_text(s: str, limit: int | None = None) -> str:
    for pat, rep in _PATTERNS:
        s = pat.sub(rep, s)
    limit = limit or get_settings().langfuse_max_field_chars
    return s if len(s) <= limit else s[:limit] + f"… [cắt {len(s) - limit} ký tự]"


def mask_data(data: Any, _depth: int = 0) -> Any:
    """Che dữ liệu nhạy cảm trong mọi input / output / metadata gửi lên Langfuse."""
    if _depth > 12:
        return "[…]"
    if isinstance(data, str):
        return mask_text(data)
    if isinstance(data, dict):
        return {k: "[REDACTED]" if isinstance(k, str) and SENSITIVE_KEY.search(k) else mask_data(v, _depth + 1)
                for k, v in list(data.items())[:200]}
    if isinstance(data, (list, tuple)):
        return [mask_data(v, _depth + 1) for v in list(data)[:200]]
    return data


def _mask_hook(*, data: Any, **_: Any) -> Any:
    try:
        return mask_data(data)
    except Exception:  # che lỗi thì không gửi dữ liệu thô
        return "[mask_error]"


# ------------------------------------------------------------------ client
def enabled() -> bool:
    return get_client() is not None


def get_client():
    """Langfuse client dùng chung, hoặc None nếu tắt / khởi tạo lỗi (chỉ thử một lần)."""
    global _client, _client_failed
    if _test_client is not None:
        return _test_client
    s = get_settings()
    if not (s.langfuse_public_key and s.langfuse_secret_key):
        return None
    if _client is not None or _client_failed:
        return _client
    with _lock:
        if _client is None and not _client_failed:
            try:
                from langfuse import Langfuse
                _client = Langfuse(public_key=s.langfuse_public_key, secret_key=s.langfuse_secret_key, base_url=s.langfuse_host,
                                   environment=s.langfuse_environment, sample_rate=s.langfuse_sample_rate, mask=_mask_hook,
                                   flush_interval=2, timeout=5)
                log.info("Langfuse tracing bật: %s (môi trường %s)", s.langfuse_host, s.langfuse_environment)
            except Exception:
                _client_failed = True
                log.exception("Không khởi tạo được Langfuse, tắt tracing")
    return _client


def use_client(client) -> None:
    """Test: thay client (Langfuse với span_exporter trong bộ nhớ). None = trở lại cấu hình thường."""
    global _test_client
    _test_client = client


def flush() -> None:
    c = get_client()
    if c is not None:
        try:
            c.flush()
        except Exception:
            log.warning("Langfuse flush lỗi", exc_info=True)


def trace_id_for(turn_id: str) -> str:
    from langfuse import Langfuse
    return Langfuse.create_trace_id(seed=turn_id)


def trace_url(turn_id: str | None) -> str | None:
    s = get_settings()
    if not turn_id or not (s.langfuse_public_key and s.langfuse_host):
        return None
    return f"{s.langfuse_host.rstrip('/')}/project/{s.langfuse_project_id}/traces/{trace_id_for(turn_id)}"


# ------------------------------------------------------------------ observation
class _Noop:
    trace_id = None

    def update(self, **_: Any) -> None:
        pass


NOOP = _Noop()


class Obs:
    """Bọc observation của Langfuse: update() không bao giờ ném lỗi."""

    def __init__(self, span) -> None:
        self._span = span

    @property
    def trace_id(self) -> str | None:
        return getattr(self._span, "trace_id", None)

    def update(self, **kw: Any) -> None:
        try:
            self._span.update(**{k: v for k, v in kw.items() if v is not None})
        except Exception:
            log.debug("Langfuse update lỗi", exc_info=True)


@contextmanager
def observe(name: str, *, as_type: str = "span", **kw: Any) -> Iterator[Obs | _Noop]:
    """Mở một observation con của observation đang chạy (hoặc trace mới). Lỗi trong khối được ghi level=ERROR rồi ném tiếp."""
    c = get_client()
    if c is None:
        yield NOOP
        return
    try:
        cm = c.start_as_current_observation(name=name, as_type=as_type, **{k: v for k, v in kw.items() if v is not None})
        span = cm.__enter__()
    except Exception:
        log.debug("Langfuse start lỗi", exc_info=True)
        yield NOOP
        return
    exc = (None, None, None)
    try:
        yield Obs(span)
    except BaseException as e:
        try:
            span.update(level="ERROR", status_message=f"{type(e).__name__}: {e}"[:500])
        except Exception:
            pass
        exc = sys.exc_info()
        raise
    finally:
        try:
            cm.__exit__(*exc)
        except Exception:
            log.debug("Langfuse end lỗi", exc_info=True)


_extra: contextvars.ContextVar[tuple[list[str], dict] | None] = contextvars.ContextVar("trace_extra", default=None)


@contextmanager
def extra(tags: list[str], metadata: dict) -> Iterator[None]:
    """Gắn thêm tag / metadata cho mọi trace mở trong khối (runner đánh giá: run_id, case_id, nhóm case)."""
    tok = _extra.set((tags, metadata))
    try:
        yield
    finally:
        _extra.reset(tok)


@contextmanager
def turn(turn_id: str, *, session_id: str, user_id: str | None, channel: str, text: str,
         tags: list[str] | None = None, metadata: dict | None = None) -> Iterator[Obs | _Noop]:
    """Trace gốc của một lượt chat: trace_id = hàm băm của turn_id; session = hội thoại; user = khách (nếu biết)."""
    c = get_client()
    if c is None:
        yield NOOP
        return
    try:
        from langfuse import propagate_attributes
        etags, emeta = _extra.get() or ([], {})
        meta = {"turn_id": turn_id, "channel": channel, **{k: str(v)[:200] for k, v in {**emeta, **(metadata or {})}.items()}}
        prop = propagate_attributes(session_id=session_id[:200], user_id=(user_id or session_id)[:200], trace_name="chat_turn",
                                    tags=[f"channel:{channel}", *(tags or []), *etags], metadata=meta)
        prop.__enter__()
    except Exception:
        log.debug("Langfuse propagate lỗi", exc_info=True)
        yield NOOP
        return
    exc = (None, None, None)
    try:
        with observe("chat_turn", as_type="agent", input={"message": text}, metadata={"turn_id": turn_id},
                     trace_context={"trace_id": trace_id_for(turn_id)}) as root:
            yield root
    except BaseException:
        exc = sys.exc_info()
        raise
    finally:
        try:
            prop.__exit__(*exc)
        except Exception:
            pass


@contextmanager
def role(name: str) -> Iterator[None]:
    """Đặt vai trò cho các lần gọi LLM bên trong (tên generation: llm.<vai trò>)."""
    tok = current_role.set(name)
    try:
        yield
    finally:
        current_role.reset(tok)
