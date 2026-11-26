"""Theo dõi sự thay đổi ý định của khách trong hội thoại.

Mỗi lượt chat đã lưu intent (Router), cảm xúc, mức khẩn (bảng turns). Từ chuỗi lượt của một hội thoại:
  1. Chia phiên: hai lượt cách nhau quá SESSION_GAP_HOURS là hai lần liên hệ khác nhau (không tính là "đổi ý" trong phiên).
  2. Ý định chính của lượt = intent nghiệp vụ đầu tiên (bỏ chitchat / other); lượt chỉ có chitchat giữ ý định trước.
  3. Mỗi lần ý định chính đổi là một "chuyển dịch", phân loại:
       escalation      chuyển từ hỏi thông tin sang khiếu nại / hoàn tiền (vấn đề đang nặng lên)
       de_escalation   từ khiếu nại / hoàn tiền về hỏi thông tin hoặc chào cảm ơn
       topic_change    đổi chủ đề ngang hàng
  4. Cảm xúc chấm điểm positive=1, neutral=0, negative=-1, angry=-2; xu hướng = hệ số góc 3 lượt cuối.
  5. Trạng thái hành trình (để nhân viên ưu tiên): escalating / cooling / stable / resolved.
Tổng hợp toàn hệ thống: ma trận chuyển ý định, đường đi phổ biến, tỉ lệ leo thang theo ý định ban đầu.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from app.insights.snapshot import Snapshot, at

SESSION_GAP_HOURS = 6
SENTIMENT_SCORE = {"positive": 1, "neutral": 0, "negative": -1, "angry": -2}
INFO_INTENTS = {"order_status", "product_info", "policy_faq", "tech_support", "web_guide"}
PROBLEM_INTENTS = {"complaint", "refund"}
SOFT = {"chitchat", "other"}
INTENT_VI = {"order_status": "Tra cứu đơn", "product_info": "Sản phẩm", "tech_support": "Kỹ thuật", "refund": "Hoàn tiền / đổi trả",
             "policy_faq": "Chính sách", "complaint": "Khiếu nại", "chitchat": "Chào hỏi", "other": "Ngoài phạm vi", "web_guide": "Hướng dẫn web"}


def primary(intents: list[str] | None) -> str | None:
    intents = list(intents or [])
    # khiếu nại / hoàn tiền nằm cùng lượt với intent khác thì coi là ý định chính (nặng hơn)
    for i in intents:
        if i in PROBLEM_INTENTS:
            return i
    return next((i for i in intents if i not in SOFT), None)


def shift_kind(a: str, b: str) -> str:
    if a in INFO_INTENTS and b in PROBLEM_INTENTS or (a == "refund" and b == "complaint"):
        return "escalation"
    if a in PROBLEM_INTENTS and (b in INFO_INTENTS or b in SOFT):
        return "de_escalation"
    return "topic_change"


def _slope(ys: list[float]) -> float:
    n = len(ys)
    if n < 2:
        return 0.0
    mx, my = (n - 1) / 2, sum(ys) / n
    den = sum((i - mx) ** 2 for i in range(n))
    return sum((i - mx) * (y - my) for i, y in enumerate(ys)) / den


def _sessions(turns: list[dict]) -> list[list[dict]]:
    out: list[list[dict]] = []
    last = None
    for t in turns:
        ts = at(t["created_at"])
        if last is None or ts is None or ts - last > timedelta(hours=SESSION_GAP_HOURS):
            out.append([])
        out[-1].append(t)
        last = ts or last
    return out


def analyze_conversation(turns: list[dict], feedback: dict[str, dict] | None = None) -> dict:
    """Hành trình của một hội thoại (lượt đã sắp theo thời gian)."""
    feedback = feedback or {}
    timeline, shifts = [], []
    sessions = _sessions(turns)
    for si, sess in enumerate(sessions):
        cur = None
        for t in sess:
            p = primary(t.get("intents"))
            fb = (feedback.get(t["turn_id"]) or {}).get("rating")
            row = {"turn_id": t["turn_id"], "at": at(t["created_at"]).isoformat(timespec="minutes") if at(t["created_at"]) else None,
                   "session": si, "intents": list(t.get("intents") or []), "primary": p or cur, "sentiment": t.get("sentiment"),
                   "urgency": t.get("urgency"), "question": (t.get("question") or "")[:160], "escalated": bool(t.get("escalated")),
                   "answered": t.get("answered"), "feedback": fb, "shift": None}
            if p and cur and p != cur:
                kind = shift_kind(cur, p)
                row["shift"] = {"from": cur, "to": p, "kind": kind}
                shifts.append({"at": row["at"], "from": cur, "to": p, "kind": kind, "session": si, "turn_id": t["turn_id"]})
            if p:
                cur = p
            timeline.append(row)

    scores = [SENTIMENT_SCORE[t["sentiment"]] for t in timeline if t.get("sentiment") in SENTIMENT_SCORE]
    last_sess = [t for t in timeline if t["session"] == len(sessions) - 1] if sessions else []
    last_scores = [SENTIMENT_SCORE[t["sentiment"]] for t in last_sess if t.get("sentiment") in SENTIMENT_SCORE][-3:]
    trend = round(_slope(last_scores), 2) if len(last_scores) >= 2 else 0.0
    last = timeline[-1] if timeline else {}
    recent_shift = next((s for s in reversed(shifts) if s["session"] == len(sessions) - 1), None)
    if not timeline:
        status = "stable"
    elif last.get("feedback") == "up" or (last.get("primary") in INFO_INTENTS | SOFT and recent_shift and recent_shift["kind"] == "de_escalation"
                                          and (last_scores[-1:] or [0])[0] >= 0):
        status = "resolved"
    elif (last_scores and last_scores[-1] <= -1 and trend < 0) or (recent_shift and recent_shift["kind"] == "escalation"
                                                                   and recent_shift["turn_id"] in {t["turn_id"] for t in last_sess[-2:]}):
        status = "escalating"
    elif trend > 0 and last_scores and last_scores[0] < 0:
        status = "cooling"
    else:
        status = "stable"
    path = []
    for t in timeline:
        if t["primary"] and (not path or path[-1] != t["primary"]):
            path.append(t["primary"])
    return {
        "turns": len(timeline), "sessions": len(sessions), "timeline": timeline, "shifts": shifts, "path": path,
        "shift_count": len(shifts), "escalations": sum(s["kind"] == "escalation" for s in shifts),
        "sentiment_start": timeline[0].get("sentiment") if timeline else None, "sentiment_end": last.get("sentiment"),
        "sentiment_trend": trend, "min_sentiment": min(scores) if scores else None, "status": status,
        "current_intent": last.get("primary"), "last_at": last.get("at"),
    }


def by_conversation(snap: Snapshot) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for t in snap.turns:
        if t.get("channel") == "guide":  # trợ lý hướng dẫn web không phải hội thoại CSKH
            continue
        out[t["user_id"]].append(t)
    return out


def journey(snap: Snapshot, user_id: str) -> dict:
    turns = by_conversation(snap).get(user_id, [])
    j = analyze_conversation(turns, snap.feedback)
    return {"user_id": user_id, "customer_id": snap.customer_of_user(user_id), **j}


def overview(snap: Snapshot, days: int = 30, limit: int = 30) -> dict:
    since = snap.now - timedelta(days=days)
    convs = by_conversation(snap)
    trans: Counter = Counter()
    paths: Counter = Counter()
    start_total: Counter = Counter()
    start_escalated: Counter = Counter()
    turns_to_escalation: list[int] = []
    rows = []
    status_count: Counter = Counter()
    for uid, turns in convs.items():
        turns = [t for t in turns if (at(t["created_at"]) or snap.now) >= since]
        if not turns:
            continue
        j = analyze_conversation(turns, snap.feedback)
        status_count[j["status"]] += 1
        for s in j["shifts"]:
            trans[(s["from"], s["to"])] += 1
        if len(j["path"]) >= 2:
            paths[" → ".join(j["path"][:4])] += 1
        if j["path"]:
            start_total[j["path"][0]] += 1
            if j["escalations"]:
                start_escalated[j["path"][0]] += 1
                first = next(i for i, t in enumerate(j["timeline"]) if t["shift"] and t["shift"]["kind"] == "escalation")
                turns_to_escalation.append(first + 1)
        rows.append({"user_id": uid, "customer_id": snap.customer_of_user(uid),
                     "customer_name": (snap.customers.get(snap.customer_of_user(uid) or "") or {}).get("name"),
                     **{k: j[k] for k in ("turns", "sessions", "path", "shift_count", "escalations", "sentiment_start", "sentiment_end",
                                          "sentiment_trend", "status", "current_intent", "last_at")}})
    order = {"escalating": 0, "cooling": 1, "stable": 2, "resolved": 3}
    rows.sort(key=lambda r: (order[r["status"]], -(r["escalations"]), r["last_at"] or ""), reverse=False)
    intents = sorted({a for a, _ in trans} | {b for _, b in trans})
    return {
        "days": days, "conversations": sum(status_count.values()), "status": dict(status_count),
        "transitions": [{"from": a, "to": b, "count": n, "kind": shift_kind(a, b)} for (a, b), n in trans.most_common()],
        "intents": intents,
        "top_paths": [{"path": p, "count": n} for p, n in paths.most_common(8)],
        "escalation_by_start": [{"intent": i, "conversations": n, "escalated": start_escalated[i],
                                 "rate": round(start_escalated[i] / n, 3)} for i, n in start_total.most_common()],
        "avg_turns_to_escalation": round(sum(turns_to_escalation) / len(turns_to_escalation), 1) if turns_to_escalation else None,
        "conversations_list": rows[:limit],
        "labels": INTENT_VI,
    }
