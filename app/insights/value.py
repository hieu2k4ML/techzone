"""Giá trị vòng đời khách hàng (CLV), dự báo xu hướng và hàng đợi ưu tiên chăm sóc.

CLV (doanh thu, đơn vị đồng) = giá trị đã mua (sau hoàn tiền) + giá trị kỳ vọng HORIZON_DAYS ngày tới:
  - Tần suất mua lại λ (lần/ngày) ước lượng có co về mặc định: λ = (số đơn - 1 + A) / (số ngày gắn bó + B).
    Khách mới 1 đơn không bị suy ra tần suất quá cao; khách lâu năm thì λ theo đúng lịch sử.
  - Xác suất còn hoạt động p_alive = exp(-recency / (1.5 x chu kỳ mua kỳ vọng)).
  - Rủi ro rời bỏ (risk_signals, tối đa 0.6) tăng thêm khi có khiếu nại đang mở, hành trình đang leo thang / khách bực, hoàn tiền bị từ chối.
  - Giá trị kỳ vọng = AOV x λ x HORIZON x p_alive x (1 - phạt rủi ro).
Phân khúc: VIP, Trung thành, Mới, Nguy cơ rời bỏ (rủi ro >= 0.5 hoặc tín hiệu xấu >= 0.3), Ngủ đông, Chưa mua (kèm điểm RFM 1-5).

Dự báo: chuỗi theo tuần (doanh thu, số đơn, khiếu nại, hội thoại, đánh giá 👎), làm trơn Holt (mức + xu hướng),
dự báo N tuần tới kèm khoảng tin cậy ~95% từ sai số một bước.

Ưu tiên: mọi việc đang chờ (phiếu mở, hoàn tiền / thao tác chờ duyệt, ca chờ khách, cảnh báo chủ động) được chấm điểm 0-100:
  giá trị khách 25% · mức nghiêm trọng 20% · cảm xúc / leo thang 15% · thời gian chờ so với SLA 15% · số tiền liên quan 10%
  · rủi ro rời bỏ 10% · nguy cơ không hài lòng 5%. P1 >= 70, P2 >= 45, còn lại P3. Mỗi việc kèm lý do (các yếu tố đóng góp lớn nhất).
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta

from app.config import get_settings
from app.insights import journey as J
from app.insights import satisfaction as S
from app.insights.snapshot import Snapshot, at

HORIZON_DAYS = 365
MIN_WEEKS = 4                  # số tuần có dữ liệu tối thiểu để dự báo
REPEAT_PRIOR_ORDERS = 0.5      # A
REPEAT_PRIOR_DAYS = 180        # B
REFUND_DONE = ("approved_pending_return", "refunded", "approved")

WEIGHTS = {"value": 0.25, "severity": 0.20, "sentiment": 0.15, "sla": 0.15, "money": 0.10, "churn": 0.10, "dissatisfaction": 0.05}
FACTOR_VI = {"value": "Khách giá trị cao", "severity": "Mức nghiêm trọng", "sentiment": "Khách bực / đang leo thang", "sla": "Chờ lâu so với SLA",
             "money": "Số tiền liên quan lớn", "churn": "Rủi ro rời bỏ", "dissatisfaction": "Dễ không hài lòng"}
SEGMENT_VI = {"vip": "VIP", "loyal": "Trung thành", "new": "Mới", "at_risk": "Nguy cơ rời bỏ", "dormant": "Ngủ đông", "prospect": "Chưa mua"}


# ------------------------------------------------------------------ CLV
def _quintile(values: list[float], v: float) -> int:
    """Điểm 1-5 theo vị trí của v trong phân phối."""
    if not values:
        return 3
    below = sum(1 for x in values if x < v)
    return min(5, 1 + int(5 * below / len(values)))


def customer_values(snap: Snapshot) -> dict[str, dict]:
    by_cust = snap.orders_by_customer()
    refunded: dict[str, int] = defaultdict(int)
    rejected: set[str] = set()
    for r in snap.refunds:
        if r.get("status") in REFUND_DONE:
            refunded[r.get("customer_id")] += int(r.get("amount") or 0)
        elif r.get("status") == "rejected":
            rejected.add(r.get("customer_id"))
    open_complaints: dict[str, int] = defaultdict(int)
    for t in snap.tickets:
        if t.get("status") != "resolved" and t.get("customer_id"):
            open_complaints[t["customer_id"]] += 1
    for c in snap.cases:
        if c.get("status") in ("awaiting_customer", "awaiting_approval") and c.get("customer_id"):
            open_complaints[c["customer_id"]] += 1
    mood: dict[str, dict] = {}
    for uid, turns in J.by_conversation(snap).items():
        cid = snap.customer_of_user(uid) or next((t.get("customer_id") for t in turns if t.get("customer_id")), None)
        if not cid:
            continue
        j = J.analyze_conversation(turns[-20:])
        prev = mood.get(cid)
        if not prev or (j["last_at"] or "") > (prev["last_at"] or ""):
            mood[cid] = j

    out: dict[str, dict] = {}
    for cid in set(snap.customers) | {c for c in by_cust if c}:
        orders = [o for o in by_cust.get(cid, []) if o.get("status") != "cancelled"]
        dates = sorted(d for d in (at(o.get("created_at")) for o in orders) if d)
        gross = sum(int(o.get("total") or 0) for o in orders)
        net = max(0, gross - refunded.get(cid, 0))
        n = len(orders)
        j = mood.get(cid) or {}
        penalty = min(0.6, 0.15 * min(open_complaints.get(cid, 0), 2) + (0.2 if j.get("status") == "escalating" else 0)
                      + (0.15 if j.get("sentiment_end") in ("angry", "negative") else 0) + (0.2 if cid in rejected else 0))
        row = {"customer_id": cid, "name": (snap.customers.get(cid) or {}).get("name") or cid, "orders": n, "revenue": net,
               "refunded": refunded.get(cid, 0), "open_complaints": open_complaints.get(cid, 0),
               "journey_status": j.get("status"), "sentiment": j.get("sentiment_end"), "refund_rejected": cid in rejected,
               "risk_signals": round(penalty, 2)}
        if not n:
            row.update(aov=0, recency_days=None, tenure_days=None, frequency_per_year=0.0, p_alive=None, churn_risk=round(penalty, 3),
                       predicted_value=0, clv=0, segment="prospect")
            out[cid] = row
            continue
        first, last = dates[0] if dates else snap.now, dates[-1] if dates else snap.now
        tenure = max(0.0, (snap.now - first).total_seconds() / 86400)
        recency = max(0.0, (snap.now - last).total_seconds() / 86400)
        lam = (n - 1 + REPEAT_PRIOR_ORDERS) / (tenure + REPEAT_PRIOR_DAYS)
        interval = 1 / lam
        p_alive = math.exp(-recency / (1.5 * interval))
        retention = p_alive * (1 - penalty)
        aov = net / n
        predicted = aov * lam * HORIZON_DAYS * retention
        row.update(aov=round(aov), recency_days=round(recency, 1), tenure_days=round(tenure, 1), frequency_per_year=round(lam * 365, 2),
                   expected_interval_days=round(interval), p_alive=round(p_alive, 3), churn_risk=round(1 - retention, 3),
                   predicted_value=round(predicted), clv=round(net + predicted))
        out[cid] = row

    buyers = [r for r in out.values() if r["orders"]]
    clvs = sorted(r["clv"] for r in buyers)
    recs = [-(r["recency_days"] or 0) for r in buyers]
    freqs = [r["orders"] for r in buyers]
    mons = [r["revenue"] for r in buyers]
    top20 = clvs[int(len(clvs) * 0.8)] if len(clvs) >= 5 else (clvs[-1] if clvs else 0)
    for r in buyers:
        r["rfm"] = {"r": _quintile(recs, -(r["recency_days"] or 0)), "f": _quintile(freqs, r["orders"]), "m": _quintile(mons, r["revenue"])}
        r["value_percentile"] = round(sum(1 for x in clvs if x <= r["clv"]) / len(clvs), 3)
        if r["p_alive"] < 0.3:
            r["segment"] = "dormant"       # lâu không mua so với chu kỳ của chính khách
        elif r["revenue"] > 0 and (r["churn_risk"] >= 0.5 or r["risk_signals"] >= 0.3):
            r["segment"] = "at_risk"       # vẫn hoạt động nhưng có tín hiệu xấu (khiếu nại mở, bực, bị từ chối hoàn tiền)
        elif r["clv"] >= top20 and len(clvs) >= 3 and r["p_alive"] >= 0.5:
            r["segment"] = "vip"
        elif r["orders"] >= 2 and r["p_alive"] >= 0.5:
            r["segment"] = "loyal"
        else:
            r["segment"] = "new" if (r["tenure_days"] or 0) < 90 else "loyal" if r["orders"] >= 2 else "dormant"
    for r in out.values():
        r.setdefault("value_percentile", 0.0)
        r.setdefault("rfm", None)
        r["segment_label"] = SEGMENT_VI[r["segment"]]
    return out


def clv_overview(snap: Snapshot, limit: int = 50) -> dict:
    vals = customer_values(snap)
    rows = sorted(vals.values(), key=lambda r: -r["clv"])
    seg: dict[str, dict] = {}
    for r in rows:
        s = seg.setdefault(r["segment"], {"segment": r["segment"], "label": SEGMENT_VI[r["segment"]], "customers": 0, "clv": 0, "revenue": 0})
        s["customers"] += 1
        s["clv"] += r["clv"]
        s["revenue"] += r["revenue"]
    at_risk_value = sum(r["predicted_value"] for r in rows if r["segment"] == "at_risk")
    return {
        "horizon_days": HORIZON_DAYS,
        "totals": {"customers": len(rows), "buyers": sum(1 for r in rows if r["orders"]), "revenue": sum(r["revenue"] for r in rows),
                   "predicted_value": sum(r["predicted_value"] for r in rows), "clv": sum(r["clv"] for r in rows),
                   "at_risk_customers": sum(1 for r in rows if r["segment"] == "at_risk"), "at_risk_predicted_value": at_risk_value},
        "segments": sorted(seg.values(), key=lambda s: -s["clv"]),
        "customers": rows[:limit],
        "method": "CLV = đã mua (sau hoàn tiền) + kỳ vọng 12 tháng = AOV x tần suất mua lại x xác suất còn hoạt động x (1 - rủi ro khiếu nại)",
    }


# ------------------------------------------------------------------ dự báo
def holt(series: list[float], horizon: int = 4, alpha: float = 0.5, beta: float = 0.3) -> dict:
    """Làm trơn hàm mũ Holt (mức + xu hướng). Trả về giá trị khớp, dự báo, khoảng ~95%."""
    if not series:
        return {"fitted": [], "forecast": [], "lower": [], "upper": [], "trend": 0.0}
    level, trend = series[0], (series[1] - series[0]) if len(series) > 1 else 0.0
    fitted, errs = [series[0]], []
    for y in series[1:]:
        pred = level + trend
        fitted.append(pred)
        errs.append(y - pred)
        new_level = alpha * y + (1 - alpha) * (level + trend)
        trend = beta * (new_level - level) + (1 - beta) * trend
        level = new_level
    rmse = math.sqrt(sum(e * e for e in errs) / len(errs)) if errs else 0.0
    fc = [max(0.0, level + (h + 1) * trend) for h in range(horizon)]
    width = [1.96 * rmse * math.sqrt(h + 1) for h in range(horizon)]
    return {"fitted": [round(x, 2) for x in fitted], "forecast": [round(x, 2) for x in fc],
            "lower": [round(max(0.0, f - w), 2) for f, w in zip(fc, width)], "upper": [round(f + w, 2) for f, w in zip(fc, width)],
            "trend": round(trend, 3), "rmse": round(rmse, 2)}


def _week_start(d: datetime) -> datetime:
    d = d.replace(hour=0, minute=0, second=0, microsecond=0)
    return d - timedelta(days=d.weekday())


def forecast(snap: Snapshot, weeks: int = 12, horizon: int = 4) -> dict:
    start = _week_start(snap.now) - timedelta(weeks=weeks - 1)
    keys = [start + timedelta(weeks=i) for i in range(weeks)]
    series = {k: [0.0] * weeks for k in ("revenue", "orders", "complaints", "conversations", "negative_feedback")}
    convs: list[set] = [set() for _ in range(weeks)]

    def idx(v) -> int | None:
        d = at(v)
        if not d or d < start:
            return None
        i = (d - start).days // 7
        return i if 0 <= i < weeks else None

    for o in snap.orders:
        i = idx(o.get("created_at"))
        if i is not None and o.get("status") != "cancelled":
            series["orders"][i] += 1
            series["revenue"][i] += o.get("total") or 0
    for rec in snap.tickets + [c for c in snap.cases if c.get("outcome") != "superseded"] + snap.refunds:
        i = idx(rec.get("created_at"))
        if i is not None:
            series["complaints"][i] += 1
    for t in snap.turns:
        i = idx(t["created_at"])
        if i is not None:
            convs[i].add(t["user_id"])
    for f in snap.feedback.values():
        i = idx(f["created_at"])
        if i is not None and f["rating"] == "down":
            series["negative_feedback"][i] += 1
    series["conversations"] = [float(len(s)) for s in convs]
    # Tuần trước khi hệ thống có dữ liệu không phải "0 thật": bỏ phần đầu toàn 0 (chung cho mọi chỉ số). Còn dưới MIN_WEEKS tuần
    # thì không dự báo (một tuần đột biến không đủ để suy ra xu hướng).
    first = next((i for i in range(weeks) if any(series[k][i] for k in series)), weeks)
    history = weeks - first
    out = {"weeks": [k.date().isoformat() for k in keys],
           "future_weeks": [(keys[-1] + timedelta(weeks=h + 1)).date().isoformat() for h in range(horizon)], "metrics": {},
           "history_weeks": history, "min_weeks": MIN_WEEKS, "reliable": history >= MIN_WEEKS}
    for name, ys in series.items():
        if history < MIN_WEEKS:
            out["metrics"][name] = {"actual": ys, "fitted": [], "forecast": [], "lower": [], "upper": [], "trend": 0.0,
                                    "last_4w": sum(ys[-4:]), "prev_4w": sum(ys[-8:-4]), "change_4w": None, "direction": "flat"}
            continue
        h = holt(ys[first:], horizon)
        h["fitted"] = [0.0] * first + h["fitted"]
        recent, prev = sum(ys[-4:]), sum(ys[-8:-4])
        mean = sum(ys) / len(ys) if ys else 0
        direction = "up" if mean and h["trend"] > 0.05 * mean else "down" if mean and h["trend"] < -0.05 * mean else "flat"
        out["metrics"][name] = {"actual": ys, **h, "last_4w": recent, "prev_4w": prev,
                                "change_4w": round((recent - prev) / prev, 3) if prev else None, "direction": direction}
    return out


# ------------------------------------------------------------------ hàng đợi ưu tiên
SEVERITY = {"refund": 0.8, "exchange": 0.75, "warranty": 0.65, "tech_support": 0.5, "human_handoff": 0.55, "case": 0.6,
            "action": 0.7, "alert_high": 0.85, "alert_medium": 0.55, "alert_low": 0.3}
SLA_HOURS = {"human_handoff": 0.25, "refund": float(get_settings().refund_sla_hours), "action": 8.0, "case": 24.0, "alert": 4.0}


def _items(snap: Snapshot) -> list[dict]:
    items = []
    pending_actions = {a["action_id"] for a in snap.actions if a.get("status") == "pending_approval"}
    for t in snap.tickets:
        if t.get("status") == "resolved":
            continue
        kind = t.get("type") or "human_handoff"
        sev = SEVERITY.get(kind, 0.5) + (0.15 if t.get("reason") in ("customer_requested", "customer_button", "angry_customer_agent_error") else 0)
        items.append({"id": t["ticket_id"], "kind": "ticket", "subtype": kind, "customer_id": t.get("customer_id"), "user_id": t.get("channel_user_id"),
                      "opened_at": t.get("created_at"), "severity": min(1.0, sev), "amount": 0, "sla_hours": SLA_HOURS.get(kind, 8.0),
                      "title": f"Phiếu {kind}" + (f" · {t['reason']}" if t.get("reason") else ""),
                      "sentiment_hint": (t.get("router") or {}).get("sentiment")})
    for r in snap.refunds:
        if r.get("status") != "pending_human_review" or r.get("action_id") in pending_actions:
            continue
        items.append({"id": r["request_id"], "kind": "refund", "subtype": r.get("reason"), "customer_id": r.get("customer_id"), "user_id": None,
                      "opened_at": r.get("created_at"), "severity": SEVERITY["refund"], "amount": r.get("amount") or 0,
                      "sla_hours": SLA_HOURS["refund"], "title": f"Hoàn tiền {r.get('order_id')} chờ duyệt"})
    for a in snap.actions:
        if a.get("status") != "pending_approval":
            continue
        f = a.get("facts") or {}
        items.append({"id": a["action_id"], "kind": "action", "subtype": a.get("action"), "customer_id": f.get("customer_id"),
                      "user_id": (a.get("links") or {}).get("user_id"), "opened_at": a.get("created_at"),
                      "severity": min(1.0, SEVERITY["action"] + (0.15 if a.get("risk") == "high" else 0)), "amount": f.get("amount") or 0,
                      "sla_hours": SLA_HOURS["action"], "title": f"{a.get('title') or a.get('action')} chờ duyệt"})
    for c in snap.cases:
        if c.get("status") != "awaiting_customer":
            continue
        items.append({"id": c["case_id"], "kind": "case", "subtype": c.get("type"), "customer_id": c.get("customer_id"), "user_id": c.get("user_id"),
                      "opened_at": c.get("created_at"), "severity": SEVERITY["case"], "amount": 0, "sla_hours": SLA_HOURS["case"],
                      "title": f"Ca {c.get('type')} chờ khách phản hồi"})
    for al in snap.alerts:
        if al.get("status") != "open":
            continue
        items.append({"id": al["alert_id"], "kind": "alert", "subtype": al.get("rule"), "customer_id": al.get("customer_id"), "user_id": None,
                      "opened_at": al.get("created_at"), "severity": SEVERITY.get(f"alert_{al.get('severity', 'medium')}", 0.5), "amount": 0,
                      "sla_hours": SLA_HOURS["alert"], "title": f"Cảnh báo {al.get('rule')}" + (f" · {al['order_id']}" if al.get("order_id") else "")})
    return items


def _user_for_customer(snap: Snapshot, cid: str | None) -> str | None:
    if not cid:
        return None
    best = None
    for uid, conv in snap.conversations.items():
        if snap.customer_of_user(uid) == cid and (best is None or str(conv.get("updated_at")) > str(best[1])):
            best = (uid, conv.get("updated_at"))
    return best[0] if best else None


def priority_queue(snap: Snapshot, limit: int = 100) -> dict:
    vals = customer_values(snap)
    m = S.model(snap)
    convs = J.by_conversation(snap)
    rows = []
    for it in _items(snap):
        cid = it["customer_id"]
        v = vals.get(cid or "") or {}
        uid = it["user_id"] or _user_for_customer(snap, cid)
        j = J.analyze_conversation(convs[uid], snap.feedback) if uid and uid in convs else {}
        sentiment = j.get("sentiment_end") or it.get("sentiment_hint")
        opened = at(it["opened_at"]) or snap.now
        wait_h = max(0.0, (snap.now - opened).total_seconds() / 3600)
        sat = S.predict_issue(snap, m, customer_id=cid, user_id=uid, opened_at=it["opened_at"], escalated=it["kind"] != "case")
        parts = {
            "value": v.get("value_percentile", 0.3) if cid else 0.3,
            "severity": it["severity"],
            "sentiment": min(1.0, {"angry": 1.0, "negative": 0.6, "neutral": 0.2, "positive": 0.0}.get(sentiment or "neutral", 0.2)
                             + (0.25 if j.get("status") == "escalating" else 0)),
            "sla": min(1.0, wait_h / it["sla_hours"] / 1.5),
            "money": min(1.0, math.log1p((it["amount"] or 0) / 1e6) / math.log1p(50)),
            "churn": v.get("churn_risk", 0.3) if cid else 0.3,
            "dissatisfaction": 1 - sat["probability"],
        }
        score = round(100 * sum(WEIGHTS[k] * parts[k] for k in WEIGHTS), 1)
        tier = "P1" if score >= 70 else "P2" if score >= 45 else "P3"
        # lý do = yếu tố thực sự cao (>= 0.5), xếp theo mức đóng góp; giá trị mặc định khi chưa rõ khách không thành lý do
        reasons = sorted(((k, WEIGHTS[k] * parts[k]) for k in WEIGHTS if parts[k] >= 0.5 and not (k in ("value", "churn") and not cid)),
                         key=lambda kv: -kv[1])[:3]
        rows.append({**{k: it[k] for k in ("id", "kind", "subtype", "title", "customer_id", "amount")}, "user_id": uid,
                     "customer_name": v.get("name"), "segment": v.get("segment_label"), "clv": v.get("clv"),
                     "opened_at": opened.isoformat(timespec="minutes"), "waiting_hours": round(wait_h, 1),
                     "sla_hours": it["sla_hours"], "sla_breached": wait_h > it["sla_hours"], "sentiment": sentiment,
                     "journey_status": j.get("status"), "score": score, "tier": tier,
                     "factors": {k: round(p, 3) for k, p in parts.items()},
                     "reasons": [FACTOR_VI[k] for k, _ in reasons],
                     "satisfaction": sat,
                     "recommendation": _recommend(tier, it, parts, sat)})
    rows.sort(key=lambda r: -r["score"])
    tiers = {t: sum(1 for r in rows if r["tier"] == t) for t in ("P1", "P2", "P3")}
    return {"items": rows[:limit], "total": len(rows), "tiers": tiers, "weights": WEIGHTS, "factor_labels": FACTOR_VI,
            "breached": sum(1 for r in rows if r["sla_breached"])}


def _recommend(tier: str, it: dict, parts: dict, sat: dict) -> str:
    if tier == "P1":
        who = "Trưởng ca / nhân viên giàu kinh nghiệm xử lý ngay"
    elif tier == "P2":
        who = "Xử lý trong ca hiện tại"
    else:
        who = "Xếp hàng xử lý thông thường"
    extra = []
    if parts["sla"] >= 0.66:
        extra.append("đã quá SLA, liên hệ lại khách trước")
    if parts["value"] >= 0.8:
        extra.append("khách giá trị cao: cân nhắc ưu đãi giữ chân")
    if sat["probability"] - sat["if_delayed_24h"] >= 0.05:
        extra.append(f"chậm thêm 24h làm khả năng hài lòng giảm {round(100 * (sat['probability'] - sat['if_delayed_24h']))} điểm %")
    return who + (": " + "; ".join(extra) if extra else "")
