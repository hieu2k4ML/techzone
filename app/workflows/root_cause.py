"""Root Cause Analysis: tìm nguyên nhân gốc rễ của nhiều khiếu nại / sự cố.

1. Gom "sự kiện tiêu cực" trong cửa sổ N ngày từ mọi nguồn: phiếu hỗ trợ, yêu cầu hoàn tiền, ca xử lý, đánh giá 👎,
   lượt chatbot lỗi, lượt bot chưa trả lời được, đơn giao trễ (cảnh báo chủ động).
2. Nhóm theo các chiều có thể là nguyên nhân: sản phẩm (lỗi hàng), đơn vị vận chuyển (trễ / giao sai / hư hỏng),
   lỗi hệ thống chatbot (theo mã lỗi), chủ đề bot chưa trả lời được (thiếu tri thức), điều kiện chính sách khách hay vướng,
   chủ đề khách hay đòi gặp người thật.
3. Mỗi nhóm đủ lớn thành một "nguyên nhân" với: số sự kiện, mức tăng so với kỳ trước, bằng chứng (mã phiếu/đơn/lượt chat),
   giả thuyết và hành động đề xuất. Xếp hạng theo trọng số mức nghiêm trọng x mức tăng.
4. Có LLM thì viết thêm đoạn tóm tắt điều hành; không có thì tóm tắt theo mẫu (phân tích vẫn đầy đủ vì tính bằng code).
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from app.config import get_settings
from app.data_store import get_store
from app.persistence import get_persistence

log = logging.getLogger(__name__)

WEIGHT = {"refund": 3.0, "ticket_exchange": 3.0, "ticket_warranty": 2.5, "ticket_tech": 2.0, "ticket_handoff": 1.5,
          "case_blocked": 1.0, "negative_feedback": 1.5, "bot_failure": 1.0, "unanswered": 1.0, "late_delivery": 2.0}
INTENT_VI = {"order_status": "tra cứu đơn", "product_info": "sản phẩm", "tech_support": "kỹ thuật", "refund": "hoàn tiền / đổi trả",
             "policy_faq": "chính sách", "complaint": "khiếu nại", "web_guide": "hướng dẫn dùng web", "other": "khác"}
REASON_VI = {"defective": "lỗi nhà sản xuất", "wrong_item": "giao sai / thiếu", "damaged_in_shipping": "hư hỏng vận chuyển",
             "change_of_mind": "đổi ý", "order_cancelled": "huỷ đơn"}
ERROR_HYPOTHESIS = {
    "router_failed": "Router (LLM phân loại câu hỏi) không phản hồi: thường do hết quota hoặc timeout của Gemini.",
    "supervisor_failed": "Bước kiểm duyệt (LLM) không phản hồi: hết quota / timeout.",
}
MIN_CLUSTER = 2


def _local(dt) -> datetime | None:
    """Đưa mọi mốc thời gian về giờ địa phương không múi giờ (so sánh được với giờ nghiệp vụ settings.now())."""
    if dt is None:
        return None
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt)
        except ValueError:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone(timedelta(hours=get_settings().report_tz_offset_hours))).replace(tzinfo=None)
    return dt


def effective_now() -> datetime:
    """Giờ nghiệp vụ (có thể bị TODAY_OVERRIDE ghim cố định) hoặc giờ thật địa phương, lấy mốc muộn hơn:
    lượt chat / đánh giá được ghi theo giờ thật nên cửa sổ phân tích phải bao được chúng."""
    real = _local(datetime.now(timezone.utc))
    return max(get_settings().now(), real)


def collect(since: datetime, until: datetime) -> list[dict]:
    """Sự kiện tiêu cực trong [since, until) (giờ địa phương)."""
    store, p = get_store(), get_persistence()
    orders: dict[str, dict] = {}

    def order(oid):
        if oid and oid not in orders:
            orders[oid] = store.get_order(oid) or {}
        return orders.get(oid) or {}

    def skus(oid, explicit=None):
        if explicit:
            return [explicit] if isinstance(explicit, str) else list(explicit)
        return [it["sku"] for it in order(oid).get("items", [])]

    ev: list[dict] = []

    def add(kind, rid, at, **kw):
        at = _local(at)
        if at and since <= at < until:
            ev.append({"kind": kind, "id": rid, "at": at, "weight": WEIGHT.get(kind, 1.0), **kw})

    for t in store.list_tickets(5000):
        kind = {"exchange": "ticket_exchange", "warranty": "ticket_warranty", "tech_support": "ticket_tech"}.get(t.get("type"), "ticket_handoff")
        intents = ((t.get("router") or {}).get("intents") or [])
        add(kind, t["ticket_id"], t.get("created_at"), customer_id=t.get("customer_id"), order_id=t.get("order_id"),
            skus=skus(t.get("order_id"), t.get("product_sku") or t.get("skus")) if kind != "ticket_handoff" else [],
            reason=t.get("reason"), intents=intents, carrier=order(t.get("order_id")).get("carrier"))
    for r in store.list_refund_requests(5000):
        add("refund", r["request_id"], r.get("created_at"), customer_id=r.get("customer_id"), order_id=r.get("order_id"),
            skus=skus(r.get("order_id"), r.get("skus")), reason=r.get("reason"), carrier=order(r.get("order_id")).get("carrier"),
            rejected=r.get("status") == "rejected")
    for c in p.cases.list(5000):
        if c.get("outcome") == "not_eligible":
            tags = c.get("tags") or {}
            add("case_blocked", c["case_id"], c.get("created_at"), customer_id=c.get("customer_id"), order_id=c.get("order_id"),
                skus=tags.get("skus") or [], reason=tags.get("reason") or c.get("type"))
    for a in p.alerts.list(5000):
        if a.get("rule") == "late_delivery":
            add("late_delivery", a["alert_id"], a.get("created_at"), customer_id=a.get("customer_id"), order_id=a.get("order_id"),
                carrier=(a.get("detail") or {}).get("carrier"))

    real_since = since.replace(tzinfo=timezone(timedelta(hours=get_settings().report_tz_offset_hours))) - timedelta(days=1)
    turns = {t["turn_id"]: t for t in p.analytics.turns_since(real_since)}
    for f in p.analytics.feedback_since(real_since):
        if f["rating"] == "down":
            t = turns.get(f["turn_id"]) or {}
            add("negative_feedback", f["turn_id"], f["created_at"], intents=list(t.get("intents") or []), comment=f.get("comment"))
    for t in turns.values():
        if t.get("failed"):
            # lượt cũ (trước khi lưu mã lỗi): lỗi mà không agent nào chạy = Router không phản hồi
            errs = list(t.get("errors") or []) or (["router:router_failed"] if not t.get("agents") else ["agent:unknown"])
            add("bot_failure", t["turn_id"], t["created_at"], error=errs[0], intents=list(t.get("intents") or []))
        elif t.get("answered") is False:
            add("unanswered", t["turn_id"], t["created_at"], intents=list(t.get("intents") or []))
    return ev


def _clusters(ev: list[dict]) -> list[dict]:
    store = get_store()
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for e in ev:
        k = e["kind"]
        if k in ("refund", "case_blocked") and e.get("reason") == "defective" or k in ("ticket_exchange", "ticket_warranty", "ticket_tech"):
            for sku in e.get("skus") or []:
                groups[("product_defect", sku)].append(e)
        if (k in ("refund", "case_blocked") and e.get("reason") in ("wrong_item", "damaged_in_shipping")) or k == "late_delivery":
            groups[("logistics", e.get("carrier") or "chưa rõ")].append(e)
        if k == "bot_failure":
            groups[("bot_failure", e.get("error") or "unknown")].append(e)
        if k == "unanswered" or (k == "negative_feedback" and e.get("intents")):
            for intent in (e.get("intents") or ["other"])[:1]:
                groups[("knowledge", intent)].append(e)
        if k == "case_blocked" or (k == "refund" and e.get("rejected")):
            groups[("policy_friction", e.get("reason") or "khác")].append(e)
        if k == "ticket_handoff" and e.get("reason") in ("customer_requested", "customer_button"):
            groups[("human_demand", (e.get("intents") or ["other"])[0])].append(e)

    out = []
    for (cat, key), items in groups.items():
        uniq = list({e["id"]: e for e in items}.values())
        if len(uniq) < MIN_CLUSTER:
            continue
        out.append(_describe(cat, key, uniq, store))
    return out


def _describe(cat: str, key: str, items: list[dict], store) -> dict:
    n = len(items)
    customers = len({e.get("customer_id") for e in items if e.get("customer_id")})
    kinds = defaultdict(int)
    for e in items:
        kinds[e["kind"]] += 1
    if cat == "product_defect":
        p = store.products.get(key, {})
        known = [i["issue"] for i in store.known_issues if i["sku"] == key]
        title = f"Sản phẩm {p.get('name', key)} phát sinh nhiều lỗi ({n} khiếu nại)"
        hypothesis = "Lỗi tập trung ở một sản phẩm: có thể do lô hàng hoặc lỗi từ hãng." + (f" Trùng lỗi đã biết: {known[0]}" if known else "")
        recs = ["Kiểm tra lô hàng / số serial các máy bị lỗi", f"Liên hệ hãng {p.get('brand', '')} xác nhận lỗi".strip(),
                "Chủ động gửi hướng dẫn khắc phục cho khách đã mua (tab Chủ động)", "Cân nhắc tạm ngừng bán nếu tỉ lệ lỗi tiếp tục tăng"]
    elif cat == "logistics":
        title = f"Vận chuyển ({key}): {n} sự cố giao trễ / giao sai / hư hỏng"
        hypothesis = "Sự cố tập trung ở một đơn vị vận chuyển hoặc khâu đóng gói, đối chiếu hàng trước khi giao."
        recs = [f"Đối soát với {key} các đơn bị ảnh hưởng", "Kiểm tra quy trình đóng gói và đối chiếu hàng trước khi giao",
                "Cân nhắc chuyển tuyến sang đơn vị khác nếu tiếp diễn"]
    elif cat == "bot_failure":
        title = f"Chatbot lỗi hệ thống ({key}): {n} lượt"
        hypothesis = ERROR_HYPOTHESIS.get(key.split(":")[-1]) or ERROR_HYPOTHESIS.get(key) or ("Agent / tool lỗi khi xử lý: " + key)
        recs = ["Kiểm tra quota và API key Gemini; cân nhắc key dự phòng hoặc bật thanh toán",
                "Semantic cache giảm số lần gọi LLM cho câu hỏi lặp lại", "Theo dõi tỉ lệ lỗi trong tab Thống kê"]
    elif cat == "knowledge":
        title = f"Bot chưa trả lời tốt chủ đề {INTENT_VI.get(key, key)} ({n} lượt chưa trả lời / bị chấm 👎)"
        hypothesis = "Tài liệu tri thức thiếu hoặc diễn đạt khác cách khách hỏi."
        recs = ["Xem tab Lỗ hổng tri thức để biết câu hỏi cụ thể và từ khoá còn thiếu", "Bổ sung mục FAQ vào tài liệu liên quan rồi chạy lại index"]
    elif cat == "policy_friction":
        title = f"Khách vướng điều kiện chính sách ({REASON_VI.get(key, key)}): {n} trường hợp"
        hypothesis = "Khách chưa nắm điều kiện (thời hạn 7 / 30 ngày, hàng đã mở hộp, danh mục không hoàn) trước khi yêu cầu."
        recs = ["Nêu rõ điều kiện đổi trả khi bán hàng và trên website", "Rà soát câu trả lời mẫu của bot cho chủ đề này"]
    else:
        title = f"Khách muốn gặp người thật khi hỏi về {INTENT_VI.get(key, key)} ({n} lần)"
        hypothesis = "Bot trả lời chưa thuyết phục hoặc thiếu quyền xử lý ở chủ đề này."
        recs = ["Đọc lại các hội thoại để tìm điểm bot trả lời chưa tốt", "Bổ sung tài liệu / workflow tự động cho chủ đề này"]
    return {"category": cat, "key": key, "title": title, "count": n, "customers": customers, "kinds": dict(kinds),
            "weight": round(sum(e["weight"] for e in items), 1), "hypothesis": hypothesis, "recommendations": recs,
            "evidence": [{"kind": e["kind"], "id": e["id"], "order_id": e.get("order_id"), "at": e["at"].isoformat(timespec="minutes")}
                         for e in sorted(items, key=lambda e: e["at"], reverse=True)[:8]]}


def analyze(days: int | None = None, now: datetime | None = None, use_llm: bool = True) -> dict:
    s = get_settings()
    days = days or s.rca_window_days
    now = now or effective_now()
    cur = collect(now - timedelta(days=days), now + timedelta(minutes=1))
    prev = collect(now - timedelta(days=2 * days), now - timedelta(days=days))
    clusters = _clusters(cur)
    prev_counts = {(c["category"], c["key"]): c["count"] for c in _clusters(prev)}
    for c in clusters:
        before = prev_counts.get((c["category"], c["key"]), 0)
        c["previous"] = before
        c["is_new"] = before == 0  # kỳ trước không có: "mới xuất hiện" (tỉ lệ tăng không có nghĩa)
        c["growth"] = round((c["count"] - before) / before, 2) if before else None
        c["score"] = round(c["weight"] * (2.0 if c["is_new"] else 1 + max(0.0, c["growth"])), 1)
        share = c["count"] / max(len(cur), 1)
        c["confidence"] = "high" if c["count"] >= 5 and share >= 0.3 else "medium" if c["count"] >= 3 else "low"
    clusters.sort(key=lambda c: -c["score"])
    totals = defaultdict(int)
    for e in cur:
        totals[e["kind"]] += 1
    report = {"generated_at": now.isoformat(timespec="seconds"), "window_days": days, "events": len(cur), "previous_events": len(prev),
              "by_kind": dict(totals), "causes": clusters[:8]}
    report["summary"], report["summary_source"] = _summary(report, use_llm)
    return report


def _template_summary(report: dict) -> str:
    if not report["causes"]:
        return (f"Trong {report['window_days']} ngày có {report['events']} khiếu nại / sự cố, chưa đủ để kết luận nguyên nhân chung "
                f"(mỗi nhóm cần ít nhất {MIN_CLUSTER} sự kiện).")
    top = "; ".join(f"{i + 1}) {c['title']}" for i, c in enumerate(report["causes"][:3]))
    trend = report["events"] - report["previous_events"]
    return (f"Trong {report['window_days']} ngày có {report['events']} khiếu nại / sự cố "
            f"({'tăng' if trend > 0 else 'giảm' if trend < 0 else 'không đổi'} {abs(trend)} so với kỳ trước). Nguyên nhân nổi bật: {top}.")


def _summary(report: dict, use_llm: bool) -> tuple[str, str]:
    if not use_llm or not report["causes"]:
        return _template_summary(report), "template"
    from app import llm
    try:
        out = llm.structured(
            role="supervisor",
            system=("Bạn là chuyên gia vận hành CSKH. Viết tóm tắt điều hành 3-5 câu tiếng Việt cho báo cáo nguyên nhân gốc dưới đây: "
                    "nêu nguyên nhân quan trọng nhất, mức độ, và việc nên làm trước. Chỉ dùng số liệu có trong báo cáo, không bịa."),
            messages=[{"role": "user", "content": json.dumps({k: report[k] for k in ("window_days", "events", "previous_events", "by_kind")}
                                                             | {"causes": [{k: c[k] for k in ("title", "count", "growth", "hypothesis", "recommendations")}
                                                                           for c in report["causes"][:5]]}, ensure_ascii=False)}],
            schema={"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"], "additionalProperties": False},
            max_tokens=800)
        if out.get("summary"):
            return out["summary"].strip(), "llm"
    except Exception:
        log.warning("RCA: LLM không tóm tắt được, dùng mẫu", exc_info=True)
    return _template_summary(report), "template"


def complaints_since(since: datetime) -> int:
    """Số sự kiện tiêu cực từ `since` (Supervisor vận hành dùng để quyết định có chạy RCA không)."""
    return len(collect(since, effective_now() + timedelta(minutes=1)))
