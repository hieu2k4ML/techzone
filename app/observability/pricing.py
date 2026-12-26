"""Chi phí ước tính theo token (USD). Bảng giá cấu hình ở MODEL_PRICES_JSON: {model: [USD/1M input, USD/1M output]}."""
from __future__ import annotations

import json
import logging
from functools import lru_cache

from app.config import get_settings

log = logging.getLogger(__name__)


@lru_cache
def _table(raw: str) -> dict[str, tuple[float, float]]:
    try:
        return {k: (float(v[0]), float(v[1])) for k, v in json.loads(raw).items()}
    except (ValueError, TypeError, IndexError, AttributeError):
        log.warning("MODEL_PRICES_JSON không hợp lệ, chi phí ước tính = 0")
        return {}


def price(model: str) -> tuple[float, float]:
    t = _table(get_settings().model_prices_json)
    if model in t:
        return t[model]
    # model có hậu tố ngày / phiên bản: lấy khoá dài nhất là tiền tố
    best = max((k for k in t if model.startswith(k)), key=len, default=None)
    return t.get(best) or t.get("default") or (0.0, 0.0)


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> dict[str, float]:
    pin, pout = price(model)
    i, o = input_tokens * pin / 1e6, output_tokens * pout / 1e6
    return {"input": round(i, 8), "output": round(o, 8), "total": round(i + o, 8)}
