"""Knowledge Gap Discovery: tự tìm lỗ hổng trong hệ thống tri thức.

1. Tín hiệu: lượt bot tự nhận chưa trả lời được (answered=false), lượt bị khách chấm 👎, lượt phải chuyển nhân viên vì hệ thống
   không xử lý được. Bỏ qua câu ngoài phạm vi, chào hỏi, lỗi hệ thống (thuộc Root Cause), và câu tra cứu dữ liệu cá nhân
   (hỏi về một đơn cụ thể không phải thiếu tri thức).
2. Đo độ phủ của tài liệu cho từng câu hỏi bằng BM25 cục bộ (không gọi API): đoạn tài liệu gần nhất chứa bao nhiêu % từ khoá
   của câu hỏi, và những từ khoá nào KHÔNG xuất hiện ở bất kỳ tài liệu nào (bằng chứng mạnh nhất của lỗ hổng).
3. Gom câu hỏi gần giống nhau thành một lỗ hổng: câu đại diện, số lần, tín hiệu, từ khoá thiếu, tài liệu gần nhất, đề xuất bổ sung.
4. Gộp với lỗ hổng đã biết (không tạo trùng giữa các lần chạy); nhân viên đánh dấu đã nhận / đã bổ sung / bỏ qua.
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from app.config import get_settings
from app.persistence import get_persistence

log = logging.getLogger(__name__)

SKIP_INTENTS = {"chitchat", "other"}
DATA_LOOKUP = re.compile(r"\bDH\d{4,6}\b", re.I)
CLUSTER_SIM = 0.4
MERGE_SIM = 0.5


def mask(text: str) -> str:
    from app.guardrails import mask_pii
    return mask_pii(text)


def _tokens(text: str) -> list[str]:
    from app.rag.retriever import STOPWORDS
    from app.tools.base import strip_accents
    extra = {"duoc", "khong", "bao", "lau", "nhieu", "ko", "k", "dc", "z", "j", "giup", "vay", "hok", "hong"}
    return sorted({w for w in re.findall(r"[a-z0-9]+", strip_accents(text)) if len(w) > 1 and w not in STOPWORDS and w not in extra})


def _jaccard(a, b) -> float:
    sa, sb = set(a), set(b)
    return len(sa & sb) / len(sa | sb) if sa | sb else 0.0


@lru_cache
def _vocabulary() -> frozenset[str]:
    from app.guide import sections
    from app.rag.retriever import load_chunks
    words: set[str] = set()
    for c in load_chunks():
        words.update(_tokens(c.text))
    for title, body in sections():
        words.update(_tokens(title + " " + body))
    return frozenset(words)


def coverage(question: str) -> dict:
    """Độ phủ tài liệu cho câu hỏi: tỉ lệ từ khoá có trong đoạn gần nhất + từ khoá không có trong toàn bộ tài liệu."""
    from app.rag import get_retriever
    toks = _tokens(question)
    if not toks:
        return {"coverage": 1.0, "missing_terms": [], "nearest_source": None, "nearest_id": None}
    r = get_retriever()
    cands = r._bm25_candidates(question, 3, None, None)
    nearest = r.by_id[cands[0][0]] if cands else None
    near_toks = set(_tokens(nearest.text)) if nearest else set()
    vocab = _vocabulary()
    return {"coverage": round(len(set(toks) & near_toks) / len(toks), 2), "missing_terms": [t for t in toks if t not in vocab],
            "nearest_source": nearest.source if nearest else None, "nearest_id": nearest.id if nearest else None}


def _ticket_reasons() -> dict[str, str]:
    from app.data_store import get_store
    return {t["ticket_id"]: t.get("reason") or "" for t in get_store().list_tickets(5000)}


def _questions_from_threads(turns: list[dict]) -> dict[str, str]:
    """Lượt cũ (trước khi lưu câu hỏi vào bảng turns): đọc câu hỏi từ lịch sử hội thoại."""
    from app.graph import get_graph
    by_user: dict[str, set[str]] = {}
    for t in turns:
        if not t.get("question"):
            by_user.setdefault(t["user_id"], set()).add(t["turn_id"])
    out: dict[str, str] = {}
    for user_id, ids in list(by_user.items())[:200]:
        try:
            msgs = get_graph().get_state({"configurable": {"thread_id": user_id}}).values.get("messages", [])
        except Exception:
            continue
        last_user = None
        for m in msgs:
            if m.get("role") == "user":
                last_user = m.get("content")
            elif m.get("role") == "assistant" and m.get("turn_id") in ids and last_user:
                out[m["turn_id"]] = last_user
    return out


def signals(days: int = 30) -> list[dict]:
    """Các lượt có dấu hiệu thiếu tri thức, kèm câu hỏi (đã che SĐT/email)."""
    p = get_persistence()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    turns = [t for t in p.analytics.turns_since(since) if not t.get("failed")]
    down = {f["turn_id"] for f in p.analytics.feedback_since(since) if f["rating"] == "down"}
    reasons = _ticket_reasons()
    picked = []
    for t in turns:
        intents = set(t.get("intents") or [])
        if not intents or intents <= SKIP_INTENTS:
            continue
        sig = []
        if t.get("answered") is False:
            sig.append("unanswered")
        if t["turn_id"] in down:
            sig.append("negative")
        if t.get("escalated") and reasons.get(t.get("ticket_id") or "", "") in ("system", "supervisor_failed", ""):
            sig.append("escalated")
        if sig:
            picked.append({**t, "signals": sig})
    missing = _questions_from_threads(picked)
    out = []
    for t in picked:
        q = t.get("question") or missing.get(t["turn_id"])
        if not q or DATA_LOOKUP.search(q):
            continue
        out.append({"turn_id": t["turn_id"], "question": mask(q)[:300], "signals": t["signals"], "intents": list(t.get("intents") or []),
                    "at": t["created_at"].isoformat(timespec="minutes") if isinstance(t["created_at"], datetime) else str(t["created_at"])})
    return out


def _cluster(items: list[dict]) -> list[list[dict]]:
    groups: list[tuple[list[str], list[dict]]] = []
    for it in items:
        toks = _tokens(it["question"])
        if not toks:
            continue
        best = max(groups, key=lambda g: _jaccard(g[0], toks), default=None)
        if best and _jaccard(best[0], toks) >= CLUSTER_SIM:
            best[1].append(it)
            best[0][:] = sorted(set(best[0]) | set(toks))
        else:
            groups.append((list(toks), [it]))
    return [g[1] for g in groups]


def _suggestion(rep: str, cov: dict) -> str:
    near = cov.get("nearest_source")
    if cov["missing_terms"]:
        return (f"Tài liệu chưa có thông tin về: {', '.join(cov['missing_terms'][:6])}. Bổ sung mục FAQ trả lời “{rep}”"
                + (f" vào tài liệu gần nhất ({near.split(' > ')[0]})." if near else "."))
    return (f"Tài liệu có nội dung gần ({near or 'không rõ'}) nhưng bot vẫn chưa trả lời được: viết lại mục này rõ ràng hơn, "
            f"thêm câu hỏi mẫu “{rep}” và các cách hỏi tương tự.")


def discover(days: int = 30) -> dict:
    s = get_settings()
    items = signals(days)
    repo = get_persistence().gaps
    known = [g for g in repo.list(5000) if g.get("status") in ("open", "accepted")]
    now = s.now().isoformat(timespec="seconds")
    created, updated = [], []
    for group in _cluster(items):
        rep = Counter(i["question"] for i in group).most_common(1)[0][0]
        toks = sorted({t for i in group for t in _tokens(i["question"])})
        cov = coverage(rep)
        sig = Counter(x for i in group for x in i["signals"])
        intents = Counter(x for i in group for x in i["intents"])
        examples = [{k: i[k] for k in ("question", "turn_id", "signals", "at")} for i in group[:6]]
        match = max(known, key=lambda g: _jaccard(g.get("key_tokens") or [], toks), default=None)
        if match and _jaccard(match.get("key_tokens") or [], toks) >= MERGE_SIM:
            seen = {e["turn_id"] for e in match.get("examples") or []}
            new = [e for e in examples if e["turn_id"] not in seen]
            if new:
                repo.update(match["gap_id"], {"examples": (new + (match.get("examples") or []))[:8], "count": (match.get("count") or 0) + len(new),
                                              "last_seen": now, "coverage": cov["coverage"], "missing_terms": cov["missing_terms"],
                                              "signals": dict(Counter(match.get("signals") or {}) + sig)})
                updated.append(match["gap_id"])
            continue
        g = repo.add({"title": rep, "key_tokens": toks, "examples": examples, "count": len(group), "signals": dict(sig),
                      "intents": [k for k, _ in intents.most_common(3)], "coverage": cov["coverage"], "missing_terms": cov["missing_terms"],
                      "nearest_source": cov["nearest_source"], "suggestion": _suggestion(rep, cov), "status": "open",
                      "first_seen": now, "last_seen": now, "created_at": now})
        known.append(g)
        created.append(g["gap_id"])
    return {"signals": len(items), "created": created, "updated": updated, "open": sum(g.get("status") == "open" for g in repo.list(5000))}


def list_gaps(status: str | None = None, limit: int = 200) -> list[dict]:
    rows = get_persistence().gaps.list(5000)
    if status:
        wanted = set(status.split(","))
        rows = [g for g in rows if g.get("status") in wanted]
    return sorted(rows, key=lambda g: (g.get("status") != "open", -(g.get("count") or 0)))[:limit]


def set_status(gap_id: str, status: str, by: str, note: str | None = None) -> dict | None:
    return get_persistence().gaps.update(gap_id, {"status": status, "updated_by": by, "note": note,
                                                  "updated_at": get_settings().now().isoformat(timespec="seconds")})


def unanswered_since(since: datetime) -> int:
    p = get_persistence()
    return sum(1 for t in p.analytics.turns_since(since) if t.get("answered") is False and not t.get("failed"))
