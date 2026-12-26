"""Đối soát thanh toán online: hỏi cổng giao dịch còn treo và lập báo cáo đối soát theo ngày.

1. check_pending() (chạy nền mỗi PAYMENT_RECONCILE_INTERVAL_SECONDS): giao dịch "pending" quá PAYMENT_CHECK_AFTER_MINUTES mà
   chưa có IPN thì hỏi thẳng cổng (VNPay querydr / MoMo query). Cổng nói đã trả -> ghi nhận như IPN (service.apply: kiểm tra số
   tiền, cập nhật đơn đúng một lần); cổng nói thất bại -> đóng giao dịch; quá hạn link + PAYMENT_EXPIRE_GRACE_MINUTES mà cổng
   vẫn không có / khách chưa trả -> đóng là "expired". Giao dịch của cổng thử nghiệm không có ai để hỏi: chỉ đóng khi hết hạn.
2. build_report(day) (mỗi ngày sau PAYMENT_REPORT_HOUR giờ sáng cho ngày hôm trước, hoặc nhân viên bấm chạy): đối chiếu từng
   giao dịch trong ngày (giờ VN) với đơn hàng và với cổng:
   - giao dịch đã trả nhưng đơn chưa ghi nhận -> tự sửa (đơn còn "awaiting_payment") — vd. server lỗi giữa chừng;
   - đơn được trả hai lần, tiền về khi đơn đã huỷ mà chưa có yêu cầu hoàn tiền;
   - verify=True: hỏi lại cổng mọi giao dịch đã ghi nhận (cổng không xác nhận / lệch số tiền -> lỗi nghiêm trọng) và giao dịch
     thất bại (cổng nói đã trả -> ghi nhận muộn);
   - đơn "đã thanh toán" bằng VNPay / MoMo mà không có giao dịch thành công nào (nhân viên bấm "Đã nhận tiền" thủ công).
   Báo cáo lưu ở kho payment_reconciliations (revision 0003) để xem lại / xuất CSV.
"""
from __future__ import annotations

import logging
import secrets
from datetime import date, datetime, time, timedelta, timezone

from app.config import get_settings
from app.payments import service
from app.payments.gateways import VN_TZ, Result, Status
from app.payments.repo import now_utc
from app.persistence import get_persistence

log = logging.getLogger(__name__)

# Mã "chờ khách" của cổng: quá hạn link mà vẫn ở trạng thái này thì khách đã bỏ dở, đóng được.
# Mã khác ở trạng thái pending (VNPay 07 nghi gian lận, MoMo 7000 / 7002 / 9000 đang xử lý) thì để nhân viên xem.
WAITING_CODES = ("01", "1000")
SEVERITY = {"gateway_not_paid": "high", "gateway_amount_mismatch": "high", "cancelled_without_refund": "high",
            "order_missing": "high", "duplicate_payment": "medium", "stuck": "medium", "order_not_updated": "medium",
            "late_success": "medium", "paid_without_gateway": "low", "query_error": "low"}


def _request_id(txn_ref: str) -> str:
    return f"Q{txn_ref[-20:]}{secrets.token_hex(4).upper()}"[:32]


def _final_deadline(txn: dict) -> datetime:
    return datetime.fromisoformat(txn["expires_at"]) + timedelta(minutes=get_settings().payment_expire_grace_minutes)


def _expire(txn: dict, detail: str) -> bool:
    return service.get_repo().settle(txn["txn_ref"], "failed", {"result_code": "expired", "message": detail}) is not None


def query(txn: dict) -> Status:
    """Hỏi cổng trạng thái một giao dịch (không đổi gì trong DB)."""
    g = service.gateway(txn["provider"])
    if txn.get("sandbox") or g is None or g.sandbox:
        return Status("error", "Giao dịch cổng thử nghiệm / cổng chưa cấu hình: không truy vấn được")
    return g.query(txn, request_id=_request_id(txn["txn_ref"]))


def check_one(txn: dict) -> dict:
    """Hỏi cổng một giao dịch pending và áp kết quả. Trả về {txn_ref, state, outcome, detail}."""
    repo, now = service.get_repo(), now_utc()
    final = now >= _final_deadline(txn)
    if txn.get("sandbox") or service.gateway(txn["provider"]) is None:
        if final and _expire(txn, "Hết hạn thanh toán"):
            return {"txn_ref": txn["txn_ref"], "state": "not_found", "outcome": "expired", "detail": "Hết hạn thanh toán"}
        return {"txn_ref": txn["txn_ref"], "state": "pending", "outcome": "waiting", "detail": "Chưa có kết quả"}
    st = query(txn)
    repo.mark_checked(txn["txn_ref"], st.state)
    out = {"txn_ref": txn["txn_ref"], "state": st.state, "outcome": "waiting", "detail": st.detail}
    if st.state in ("paid", "failed") and st.result:
        out["outcome"] = service.apply(txn["provider"], st.result).status
    elif final and (st.state == "not_found" or (st.state == "pending" and st.result and st.result.code in WAITING_CODES)):
        if _expire(txn, f"Hết hạn thanh toán ({st.detail})"):
            out["outcome"] = "expired"
    elif st.state == "error":
        out["outcome"] = "error"
        log.warning("Không truy vấn được giao dịch %s: %s", txn["txn_ref"], st.detail)
    return out


def check_pending(limit: int = 50) -> dict:
    """Một lượt hỏi các giao dịch còn treo. Chạy ở nhiều worker cùng lúc cũng an toàn (settle / apply có điều kiện)."""
    s, now = get_settings(), now_utc()
    due = service.get_repo().due_for_check(
        older_than=now - timedelta(minutes=s.payment_check_after_minutes),
        checked_before=now - timedelta(seconds=max(30, s.payment_reconcile_interval_seconds - 10)), limit=limit)
    items = []
    for txn in due:
        try:
            items.append(check_one(txn))
        except Exception:
            log.exception("Đối soát giao dịch %s lỗi", txn["txn_ref"])
            items.append({"txn_ref": txn["txn_ref"], "state": "error", "outcome": "error", "detail": "Lỗi nội bộ"})
    counts: dict[str, int] = {}
    for it in items:
        counts[it["outcome"]] = counts.get(it["outcome"], 0) + 1
    if items:
        log.info("Đối soát giao dịch treo: %s", counts)
    return {"checked": len(items), "counts": counts, "items": items}


# ------------------------------------------------------------------ báo cáo theo ngày
def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(), VN_TZ).astimezone(timezone.utc)
    return start, start + timedelta(days=1)


def _issue(kind: str, txn: dict | None, detail: str, *, fixed: bool = False, order_id: str | None = None) -> dict:
    return {"kind": kind, "severity": SEVERITY.get(kind, "low"), "txn_ref": txn and txn["txn_ref"],
            "order_id": order_id or (txn and txn["order_id"]), "provider": txn and txn["provider"],
            "amount": txn and txn["amount"], "detail": detail, "fixed": fixed}


def _refund_requested(order_id: str) -> bool:
    from app import actions
    if actions.find_by_key(f"refund-after-cancel:{order_id}"):
        return True
    return any(r.get("order_id") == order_id for r in get_persistence().refunds.list(2000))


def build_report(day: date, *, verify: bool = True, actor: str = "system", save: bool = True) -> dict:
    repo, orders = service.get_repo(), get_persistence().orders
    start, end = day_bounds(day)
    issues: list[dict] = []
    txns = repo.between(start, end)

    # 1) giao dịch còn treo trong ngày: hỏi cổng trước khi đối chiếu
    for i, t in enumerate(txns):
        if t["status"] == "pending":
            r = check_one(t)
            if r["outcome"] == "error" and not t.get("sandbox"):
                issues.append(_issue("query_error", t, r["detail"]))
            txns[i] = repo.get(t["txn_ref"]) or t
            if r["outcome"] in ("paid", "failed") and txns[i]["status"] == "paid":
                issues.append(_issue("late_success", txns[i], "IPN không tới; đối soát hỏi cổng và đã ghi nhận", fixed=True))

    # 2) giao dịch thất bại mà cổng lại báo đã trả (IPN lỗi rồi khách được trừ tiền)
    if verify:
        for i, t in enumerate(txns):
            if t["status"] != "failed" or t.get("sandbox") or t.get("result_code") == "create_failed":
                continue
            st = query(t)
            if st.state == "paid" and st.result and service.apply(t["provider"], st.result).status == "paid":
                txns[i] = repo.get(t["txn_ref"]) or t
                issues.append(_issue("late_success", txns[i], "Ghi nhận thất bại nhưng cổng xác nhận đã trừ tiền: đã ghi nhận lại",
                                     fixed=True))

    # 3) giao dịch đã trả <-> đơn hàng <-> cổng
    for t in txns:
        if t["status"] == "pending":
            issues.append(_issue("stuck", t, f"Chưa có kết quả cuối ({t.get('check_state') or 'chưa hỏi được cổng'})"))
            continue
        if t["status"] != "paid":
            continue
        order = orders.get(t["order_id"])
        if not order:
            issues.append(_issue("order_missing", t, "Giao dịch đã trả cho đơn không tồn tại"))
            continue
        if order.get("payment_txn") == t["txn_ref"]:
            if order.get("status") == "cancelled" and not _refund_requested(order["order_id"]):
                issues.append(_issue("cancelled_without_refund", t, "Tiền về cho đơn đã huỷ nhưng chưa có yêu cầu hoàn tiền"))
        elif order.get("payment_status") == "awaiting_payment":
            service._on_paid(t, Result(t["txn_ref"], t["amount"], True, t.get("result_code") or "", t.get("message") or "",
                                       t.get("provider_txn_id")))
            fixed = (orders.get(t["order_id"]) or {}).get("payment_status") == "paid"
            issues.append(_issue("order_not_updated", t, "Giao dịch đã trả nhưng đơn vẫn chờ thanh toán"
                                 + (": đã cập nhật đơn" if fixed else ""), fixed=fixed))
        else:
            issues.append(_issue("duplicate_payment", t, f"Đơn đã được thanh toán bằng giao dịch {order.get('payment_txn') or 'khác'}"
                                 ": cần hoàn lại khoản này"))
        if verify and not t.get("sandbox"):
            st = query(t)
            if st.state == "error":
                issues.append(_issue("query_error", t, st.detail))
            elif st.state != "paid":
                issues.append(_issue("gateway_not_paid", t, f"Cổng không xác nhận đã trả: {st.detail}"))
            elif st.result and st.result.amount != t["amount"]:
                issues.append(_issue("gateway_amount_mismatch", t, f"Cổng ghi {st.result.amount:,}đ".replace(",", ".")))

    # 4) đơn "đã thanh toán" online mà không có giao dịch thành công nào
    for oid in sorted({t["order_id"] for t in txns}):
        order = orders.get(oid)
        if order and order.get("payment_status") == "paid" and service.is_online(order.get("payment_method")):
            if not any(x["status"] == "paid" for x in repo.by_order(oid)):
                issues.append(_issue("paid_without_gateway", None, "Đơn ghi đã thanh toán nhưng cổng không có giao dịch thành công "
                                     "(nhân viên xác nhận thủ công?)", order_id=oid))

    totals: dict[str, dict] = {}
    for t in txns:
        key = t["provider"] + (":sandbox" if t.get("sandbox") else "")
        b = totals.setdefault(key, {"provider": t["provider"], "sandbox": bool(t.get("sandbox")), "transactions": 0,
                                    "paid": 0, "paid_amount": 0, "failed": 0, "expired": 0, "pending": 0})
        b["transactions"] += 1
        if t["status"] == "paid":
            b["paid"] += 1
            b["paid_amount"] += t["amount"]
        elif t["status"] == "pending":
            b["pending"] += 1
        elif t.get("result_code") == "expired":
            b["expired"] += 1
        else:
            b["failed"] += 1
    open_issues = [i for i in issues if not i["fixed"]]
    report = {"day": day.isoformat(), "verify": verify, "actor": actor, "created_at": now_utc().isoformat(timespec="seconds"),
              "status": "issues" if open_issues else "ok", "transactions": len(txns),
              "paid_amount": sum(b["paid_amount"] for b in totals.values() if not b["sandbox"]),
              "totals": sorted(totals.values(), key=lambda b: (b["sandbox"], b["provider"])),
              "issues": issues, "open_issues": len(open_issues),
              "rows": [{k: t.get(k) for k in ("txn_ref", "order_id", "provider", "amount", "status", "sandbox", "created_at",
                                              "settled_at", "provider_txn_id", "result_code", "message", "check_state")}
                       for t in txns]}
    if save:
        report = get_persistence().recons.add(report)
    if open_issues:
        log.warning("Đối soát ngày %s: %d vấn đề cần xử lý", day, len(open_issues))
    return report


def reports(limit: int = 60) -> list[dict]:
    """Báo cáo đã lưu, mới nhất trước (bỏ danh sách giao dịch cho gọn)."""
    return [{k: v for k, v in r.items() if k != "rows"} for r in get_persistence().recons.list(limit)]


def has_report(day: date) -> bool:
    return any(r.get("day") == day.isoformat() and r.get("actor") == "system" for r in get_persistence().recons.list(200))


def report_due() -> date | None:
    """Ngày cần lập báo cáo tự động: hôm qua, sau PAYMENT_REPORT_HOUR giờ sáng (giờ VN), nếu chưa có."""
    now_vn = datetime.now(VN_TZ)
    yesterday = now_vn.date() - timedelta(days=1)
    if now_vn.hour >= get_settings().payment_report_hour and not has_report(yesterday):
        return yesterday
    return None
