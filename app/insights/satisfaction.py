"""Ước lượng khả năng khách hài lòng sau khi vấn đề được giải quyết.

Mô hình: hồi quy logistic, ước lượng MAP với prior Gaussian đặt quanh các trọng số giả định nghiệp vụ (PRIOR):
    P(hài lòng) = sigmoid(w · x)       loss = log-loss có trọng số + λ/2 · ||w - w_prior||²
- Chưa có phản hồi thật: dự đoán = prior (giả định có ghi rõ trong PRIOR, ví dụ chờ lâu / bị từ chối hoàn tiền làm giảm hài lòng).
- Có phản hồi: trọng số dịch dần theo dữ liệu; đặc trưng nào dữ liệu chưa có biến thiên thì giữ nguyên giả định.
Nhãn huấn luyện (phản hồi thực tế):
  - 👍 / 👎 của khách cho từng câu trả lời (trọng số 1.0)
  - Kết quả sau xử lý (trọng số WEAK_WEIGHT): phiếu / ca đã xong mà khách KHÔNG quay lại khiếu nại trong REPEAT_DAYS ngày → hài lòng;
    khách quay lại khiếu nại → không hài lòng.
Đánh giá: khi đủ MIN_EVAL nhãn, kiểm định chéo 5 phần (Brier, AUC) so với mô hình chỉ đoán tỉ lệ chung.
Mọi dự đoán kèm phần đóng góp của từng yếu tố để nhân viên hiểu vì sao.
"""
from __future__ import annotations

import math
import random
import threading
from collections import defaultdict
from datetime import timedelta

from app.insights import journey as J
from app.insights.snapshot import Snapshot, at

FEATURES = ["bias", "answered", "failed", "escalated", "sentiment", "sentiment_delta", "problem", "escalations", "turns",
            "latency", "prior_complaints", "wait", "refund_rejected", "refund_approved"]
# Giả định nghiệp vụ ban đầu (log-odds). Đặc trưng đã chuẩn hoá về khoảng ~[0, 1] (sentiment: [-1, 0.5]).
PRIOR = {"bias": 0.8, "answered": 1.0, "failed": -1.5, "escalated": -0.3, "sentiment": 1.2, "sentiment_delta": 0.8, "problem": -0.6,
         "escalations": -0.8, "turns": -0.5, "latency": -0.3, "prior_complaints": -0.7, "wait": -1.2, "refund_rejected": -1.5,
         "refund_approved": 0.7}
LABEL_VI = {"bias": "Mức nền", "answered": "Đã trả lời được câu hỏi", "failed": "Bot lỗi hệ thống", "escalated": "Phải chuyển nhân viên",
            "sentiment": "Cảm xúc hiện tại", "sentiment_delta": "Cảm xúc cải thiện trong phiên", "problem": "Là khiếu nại / hoàn tiền",
            "escalations": "Số lần leo thang ý định", "turns": "Số lượt trao đổi", "latency": "Thời gian bot phản hồi",
            "prior_complaints": "Khiếu nại trước đó (90 ngày)", "wait": "Thời gian chờ xử lý", "refund_rejected": "Hoàn tiền bị từ chối",
            "refund_approved": "Hoàn tiền được duyệt"}
PRIOR_STRENGTH = 4.0      # λ: càng lớn càng bám giả định
WEAK_WEIGHT = 0.4
REPEAT_DAYS = 7
MIN_EVAL = 20


def sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


# ------------------------------------------------------------------ đặc trưng
def _cap(x: float, hi: float) -> float:
    return max(0.0, min(1.0, x / hi))


def features(*, answered=None, failed=False, escalated=False, sentiment=None, sentiment_start=None, problem=False, escalations=0,
             turns=1, latency_ms=0, prior_complaints=0, wait_hours=0.0, refund_rejected=False, refund_approved=False) -> dict[str, float]:
    s = J.SENTIMENT_SCORE.get(sentiment or "neutral", 0)
    s0 = J.SENTIMENT_SCORE.get(sentiment_start or sentiment or "neutral", 0)
    return {
        "bias": 1.0,
        "answered": 0.5 if answered is None else float(bool(answered)),
        "failed": float(bool(failed)),
        "escalated": float(bool(escalated)),
        "sentiment": s / 2,
        "sentiment_delta": (s - s0) / 3,
        "problem": float(bool(problem)),
        "escalations": _cap(escalations, 3),
        "turns": min(1.0, math.log1p(max(turns, 1) - 1) / math.log(11)),
        "latency": _cap(latency_ms / 1000, 30),
        "prior_complaints": _cap(prior_complaints, 3),
        "wait": min(1.0, math.log1p(max(wait_hours, 0)) / math.log1p(72)),
        "refund_rejected": float(bool(refund_rejected)),
        "refund_approved": float(bool(refund_approved)),
    }


def _customer_complaint_times(snap: Snapshot) -> dict[str, list]:
    out: dict[str, list] = defaultdict(list)
    for t in snap.tickets:
        if t.get("customer_id") and at(t.get("created_at")):
            out[t["customer_id"]].append(at(t["created_at"]))
    for c in snap.cases:
        if c.get("customer_id") and at(c.get("created_at")) and c.get("outcome") != "superseded":
            out[c["customer_id"]].append(at(c["created_at"]))
    for v in out.values():
        v.sort()
    return out


def _refund_flags(snap: Snapshot) -> dict[str, tuple[bool, bool]]:
    out: dict[str, tuple[bool, bool]] = {}
    for r in snap.refunds:
        cid = r.get("customer_id")
        if not cid:
            continue
        rej, app = out.get(cid, (False, False))
        out[cid] = (rej or r.get("status") == "rejected", app or (r.get("status") or "").startswith("approved"))
    return out


def _prior_count(times: list, before, days: int = 90) -> int:
    return sum(1 for t in times if before - timedelta(days=days) <= t < before)


def training_set(snap: Snapshot) -> list[tuple[dict, int, float, str]]:
    """(đặc trưng, nhãn, trọng số, nguồn)."""
    rows = []
    comp = _customer_complaint_times(snap)
    refunds = _refund_flags(snap)
    for uid, turns in J.by_conversation(snap).items():
        j = J.analyze_conversation(turns, snap.feedback)
        for i, t in enumerate(j["timeline"]):
            fb = t.get("feedback")
            if fb not in ("up", "down"):
                continue
            sess = [x for x in j["timeline"][: i + 1] if x["session"] == t["session"]]
            raw = turns[i]
            cid = snap.turn_customer(raw)
            ts = at(raw["created_at"])
            rej, app = refunds.get(cid, (False, False)) if cid else (False, False)
            x = features(answered=t.get("answered"), failed=raw.get("failed"), escalated=t["escalated"], sentiment=t.get("sentiment"),
                         sentiment_start=sess[0].get("sentiment"), problem=(t["primary"] in J.PROBLEM_INTENTS),
                         escalations=sum(1 for y in sess if y["shift"] and y["shift"]["kind"] == "escalation"), turns=len(sess),
                         latency_ms=raw.get("latency_ms") or 0, prior_complaints=_prior_count(comp.get(cid, []), ts) if cid and ts else 0,
                         refund_rejected=rej, refund_approved=app)
            rows.append((x, int(fb == "up"), 1.0, "feedback"))
    # kết quả sau xử lý: khách có quay lại khiếu nại không
    for rec, rid_key in [(t, "ticket_id") for t in snap.tickets if t.get("status") == "resolved"] + \
                        [(c, "case_id") for c in snap.cases if c.get("status") in ("resolved", "closed") and c.get("outcome") not in ("superseded", None)]:
        cid = rec.get("customer_id")
        opened, closed = at(rec.get("created_at")), at(rec.get("resolved_at") or rec.get("updated_at"))
        if not cid or not opened or not closed or closed + timedelta(days=REPEAT_DAYS) > snap.now:
            continue  # chưa đủ thời gian quan sát
        repeat = any(closed < t <= closed + timedelta(days=REPEAT_DAYS) for t in comp.get(cid, []))
        rej, app = refunds.get(cid, (False, False))
        sentiment = (rec.get("router") or {}).get("sentiment")
        x = features(answered=True, escalated=rid_key == "ticket_id", sentiment=sentiment, problem=True,
                     prior_complaints=_prior_count(comp.get(cid, []), opened), wait_hours=(closed - opened).total_seconds() / 3600,
                     refund_rejected=rej, refund_approved=app)
        rows.append((x, int(not repeat), WEAK_WEIGHT, "outcome"))
    return rows


# ------------------------------------------------------------------ mô hình
class Model:
    def __init__(self, w: dict[str, float], n: int = 0, sources: dict | None = None, evaluation: dict | None = None) -> None:
        self.w, self.n, self.sources, self.evaluation = w, n, sources or {}, evaluation

    def predict(self, x: dict[str, float]) -> float:
        return sigmoid(sum(self.w[f] * x.get(f, 0.0) for f in FEATURES))

    def explain(self, x: dict[str, float], top: int = 5) -> list[dict]:
        """Đóng góp của từng yếu tố (log-odds) so với mức nền."""
        parts = [{"feature": f, "label": LABEL_VI[f], "value": round(x.get(f, 0.0), 3), "effect": round(self.w[f] * x.get(f, 0.0), 3)}
                 for f in FEATURES if f != "bias" and abs(self.w[f] * x.get(f, 0.0)) >= 0.02]
        return sorted(parts, key=lambda p: -abs(p["effect"]))[:top]

    def summary(self) -> dict:
        return {"samples": self.n, "sources": self.sources, "evaluation": self.evaluation,
                "mode": "prior" if self.n == 0 else "learned",
                "weights": [{"feature": f, "label": LABEL_VI[f], "prior": PRIOR[f], "weight": round(self.w[f], 3),
                             "shift": round(self.w[f] - PRIOR[f], 3)} for f in FEATURES]}


def fit(rows: list[tuple[dict, int, float, str]], prior_strength: float = PRIOR_STRENGTH, iters: int = 400, lr: float = 0.3) -> dict[str, float]:
    w = dict(PRIOR)
    if not rows:
        return w
    total_w = sum(r[2] for r in rows)
    for _ in range(iters):
        grad = {f: prior_strength * (w[f] - PRIOR[f]) / total_w for f in FEATURES}
        for x, y, sw, _src in rows:
            err = (sigmoid(sum(w[f] * x[f] for f in FEATURES)) - y) * sw / total_w
            for f in FEATURES:
                grad[f] += err * x[f]
        for f in FEATURES:
            w[f] -= lr * grad[f]
    return w


def _auc(scores: list[float], labels: list[int]) -> float | None:
    pos = [s for s, y in zip(scores, labels) if y == 1]
    neg = [s for s, y in zip(scores, labels) if y == 0]
    if not pos or not neg:
        return None
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def evaluate(rows: list, k: int = 5, seed: int = 7) -> dict | None:
    rows = [r for r in rows if r[3] == "feedback"] or rows
    if len(rows) < MIN_EVAL:
        return None
    idx = list(range(len(rows)))
    random.Random(seed).shuffle(idx)
    preds, labels, base = [], [], []
    for fold in range(k):
        test = set(idx[fold::k])
        train = [rows[i] for i in idx if i not in test]
        w = fit(train)
        m = Model(w)
        rate = sum(r[1] for r in train) / len(train)
        for i in test:
            preds.append(m.predict(rows[i][0]))
            labels.append(rows[i][1])
            base.append(rate)
    brier = sum((p - y) ** 2 for p, y in zip(preds, labels)) / len(labels)
    brier0 = sum((p - y) ** 2 for p, y in zip(base, labels)) / len(labels)
    prior = Model(dict(PRIOR))
    brier_prior = sum((prior.predict(rows[i][0]) - rows[i][1]) ** 2 for i in idx) / len(idx)
    return {"folds": k, "samples": len(rows), "brier": round(brier, 4), "brier_baseline": round(brier0, 4),
            "brier_prior_only": round(brier_prior, 4), "auc": None if _auc(preds, labels) is None else round(_auc(preds, labels), 3),
            "positive_rate": round(sum(labels) / len(labels), 3)}


_lock = threading.Lock()


def model(snap: Snapshot) -> Model:
    """Huấn luyện theo ảnh chụp dữ liệu; kết quả giữ trên chính ảnh chụp nên các phân tích dùng chung một mô hình."""
    with _lock:
        if "satisfaction_model" not in snap.cache:
            rows = training_set(snap)
            src: dict[str, int] = defaultdict(int)
            for r in rows:
                src[r[3]] += 1
            snap.cache["satisfaction_model"] = Model(fit(rows), n=len(rows), sources=dict(src), evaluation=evaluate(rows))
        return snap.cache["satisfaction_model"]


# ------------------------------------------------------------------ dự đoán cho vấn đề đang mở
def issue_features(snap: Snapshot, *, customer_id: str | None, user_id: str | None, opened_at, escalated: bool = True,
                   extra_wait_hours: float = 0.0) -> dict[str, float]:
    """Kịch bản: vấn đề được giải quyết ngay bây giờ (+ extra_wait_hours). Dùng hành trình hội thoại gần nhất của khách."""
    comp = _customer_complaint_times(snap)
    rej, app = _refund_flags(snap).get(customer_id or "", (False, False))
    j = None
    if user_id:
        turns = J.by_conversation(snap).get(user_id)
        if turns:
            j = J.analyze_conversation(turns, snap.feedback)
    last_sess = [t for t in (j or {}).get("timeline", []) if t["session"] == (j["sessions"] - 1)] if j else []
    opened = at(opened_at) or snap.now
    wait = max(0.0, (snap.now - opened).total_seconds() / 3600) + extra_wait_hours
    return features(answered=True, escalated=escalated, sentiment=(last_sess[-1]["sentiment"] if last_sess else None),
                    sentiment_start=(last_sess[0]["sentiment"] if last_sess else None), problem=True,
                    escalations=sum(1 for t in last_sess if t["shift"] and t["shift"]["kind"] == "escalation"),
                    turns=len(last_sess) or 1, prior_complaints=_prior_count(comp.get(customer_id or "", []), opened),
                    wait_hours=wait, refund_rejected=rej, refund_approved=app)


def predict_issue(snap: Snapshot, m: Model, **kw) -> dict:
    x = issue_features(snap, **kw)
    p_now = m.predict(x)
    p_later = m.predict(issue_features(snap, **kw, extra_wait_hours=24))
    return {"probability": round(p_now, 3), "if_delayed_24h": round(p_later, 3), "factors": m.explain(x)}


def overview(snap: Snapshot) -> dict:
    m = model(snap)
    rows = training_set(snap)
    # hiệu chỉnh: chia 5 nhóm theo xác suất dự đoán, so với tỉ lệ hài lòng thực tế
    buckets = [[0, 0.0, 0.0] for _ in range(5)]
    for x, y, sw, src in rows:
        p = m.predict(x)
        b = buckets[min(4, int(p * 5))]
        b[0] += 1
        b[1] += p
        b[2] += y
    calib = [{"range": f"{i * 20}-{i * 20 + 20}%", "n": b[0], "predicted": round(b[1] / b[0], 3) if b[0] else None,
              "actual": round(b[2] / b[0], 3) if b[0] else None} for i, b in enumerate(buckets)]
    fb = [f for f in snap.feedback.values() if f["rating"] in ("up", "down")]
    return {**m.summary(), "calibration": calib, "feedback_total": len(fb),
            "csat_actual": round(sum(f["rating"] == "up" for f in fb) / len(fb), 3) if fb else None}
