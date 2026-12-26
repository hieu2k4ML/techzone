"""Điểm nhận kết quả từ cổng thanh toán (return URL cho trình duyệt khách, IPN cho server VNPay / MoMo) và cổng thử nghiệm.

Nhân viên (/admin/payments): xem giao dịch theo ngày, hỏi cổng trạng thái một giao dịch, báo cáo đối soát (app/payments/reconcile.py).

Return URL và IPN dùng chung app/payments/service.handle: cả hai mang kết quả có chữ ký nên ghi nhận được ngay; cái nào đến
trước thì xử lý, cái đến sau nhận "already". Nhờ vậy chạy ở máy local (VNPay / MoMo không gọi được IPN vào localhost) khách
vẫn được ghi nhận thanh toán khi quay về từ cổng.
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from app import audit
from app.auth import current_customer, current_staff, require_admin
from app.config import get_settings
from app.payments import reconcile
from app.payments import service as payments
from app.payments.gateways import VN_TZ
from app.persistence import get_persistence
from app.schemas import ReconcileIn, SandboxCompleteIn

router = APIRouter(prefix="/payments", tags=["thanh toán"])

VNPAY_IPN = {  # mã phản hồi IPN theo tài liệu VNPay
    "paid": ("00", "Confirm Success"), "failed": ("00", "Confirm Success"), "already": ("02", "Order already confirmed"),
    "not_found": ("01", "Order not found"), "amount_mismatch": ("04", "Invalid amount"), "invalid_signature": ("97", "Invalid signature"),
}


def _result_url(outcome: payments.Outcome) -> str:
    q = {"order": outcome.order_id, "txn": outcome.txn_ref} if outcome.order_id else {"error": outcome.status}
    return f"{get_settings().frontend_url.rstrip('/')}/checkout/result?{urlencode({k: v for k, v in q.items() if v})}"


@router.get("/vnpay/return", include_in_schema=False)
async def vnpay_return(request: Request):
    outcome = await run_in_threadpool(payments.handle, "vnpay", dict(request.query_params))
    return RedirectResponse(_result_url(outcome), status_code=303)


@router.get("/vnpay/ipn")
async def vnpay_ipn(request: Request):
    """VNPay gọi (GET) khi giao dịch kết thúc. Khai báo URL này trong trang quản trị merchant VNPay."""
    try:
        outcome = await run_in_threadpool(payments.handle, "vnpay", dict(request.query_params))
    except Exception:
        payments.log.exception("IPN VNPay lỗi")
        return {"RspCode": "99", "Message": "Unknown error"}
    code, msg = VNPAY_IPN[outcome.status]
    return {"RspCode": code, "Message": msg}


@router.get("/momo/return", include_in_schema=False)
async def momo_return(request: Request):
    outcome = await run_in_threadpool(payments.handle, "momo", dict(request.query_params))
    return RedirectResponse(_result_url(outcome), status_code=303)


@router.post("/momo/ipn", status_code=204)
async def momo_ipn(request: Request):
    """MoMo gọi (POST JSON) khi giao dịch kết thúc; trả 204 để MoMo không gửi lại."""
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Sai định dạng") from None
    outcome = await run_in_threadpool(payments.handle, "momo", body if isinstance(body, dict) else {})
    if outcome.status == "invalid_signature":
        raise HTTPException(400, "Sai chữ ký")
    return Response(status_code=204)


# ------------------------------------------------------------------ cổng thử nghiệm (PAYMENT_SANDBOX=true)
def _sandbox_txn(txn_ref: str, customer: dict) -> dict:
    txn = payments.get_txn(txn_ref)
    if not get_settings().payment_sandbox or not txn or not txn.get("sandbox") or txn["customer_id"] != customer["customer_id"]:
        raise HTTPException(404, "Không tìm thấy giao dịch thử nghiệm")
    return txn


@router.get("/sandbox/{txn_ref}")
def sandbox_info(txn_ref: str, customer: dict = Depends(current_customer)):
    t = _sandbox_txn(txn_ref, customer)
    return {"txn_ref": t["txn_ref"], "order_id": t["order_id"], "provider": t["provider"],
            "provider_label": payments.PROVIDERS[t["provider"]], "amount": t["amount"], "status": t["status"],
            "expires_at": t["expires_at"]}


@router.post("/sandbox/{txn_ref}/complete")
async def sandbox_complete(txn_ref: str, body: SandboxCompleteIn, customer: dict = Depends(current_customer)):
    _sandbox_txn(txn_ref, customer)
    outcome = await run_in_threadpool(payments.sandbox_complete, txn_ref, body.success)
    return {"status": outcome.status, "order_id": outcome.order_id, "txn_ref": txn_ref}


# ------------------------------------------------------------------ nhân viên: giao dịch + đối soát
admin_router = APIRouter(prefix="/admin/payments", tags=["thanh toán"], dependencies=[Depends(current_staff)])


@admin_router.get("")
def list_payments(day: date | None = Query(None, description="Ngày (giờ VN), mặc định hôm nay"),
                  status: str | None = Query(None, pattern="^(pending|paid|failed)$")):
    d = day or datetime.now(VN_TZ).date()
    rows = payments.get_repo().between(*reconcile.day_bounds(d))
    rows = [{k: v for k, v in r.items() if k != "raw"} for r in rows if not status or r["status"] == status]
    return {"day": d.isoformat(), "items": list(reversed(rows))}


@admin_router.get("/reconciliations")
def list_reconciliations(limit: int = Query(60, ge=1, le=365)):
    return reconcile.reports(limit)


@admin_router.post("/reconciliations", status_code=201)
async def run_reconciliation(body: ReconcileIn, request: Request, admin: dict = Depends(require_admin)):
    report = await run_in_threadpool(reconcile.build_report, body.day, verify=body.verify, actor=admin["username"])
    audit.record(admin["username"], "payment.reconcile", target=body.day.isoformat(), ip=audit.ip_of(request),
                 detail={"recon_id": report.get("recon_id"), "open_issues": report["open_issues"], "verify": body.verify})
    return report


@admin_router.get("/reconciliations/{recon_id}")
def get_reconciliation(recon_id: str):
    r = get_persistence().recons.get(recon_id)
    if not r:
        raise HTTPException(404, "Không tìm thấy báo cáo đối soát")
    return r


@admin_router.get("/reconciliations/{recon_id}/csv", response_class=PlainTextResponse)
def reconciliation_csv(recon_id: str):
    r = get_reconciliation(recon_id)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["txn_ref", "order_id", "provider", "amount", "status", "sandbox", "created_at", "settled_at", "provider_txn_id",
                "result_code", "message", "issues"])
    by_txn: dict[str, list[str]] = {}
    for i in r.get("issues", []):
        if i.get("txn_ref"):
            by_txn.setdefault(i["txn_ref"], []).append(i["kind"] + (" (đã sửa)" if i.get("fixed") else ""))
    for t in r.get("rows", []):
        w.writerow([t.get(k) if t.get(k) is not None else "" for k in ("txn_ref", "order_id", "provider", "amount", "status",
                    "sandbox", "created_at", "settled_at", "provider_txn_id", "result_code", "message")]
                   + ["; ".join(by_txn.get(t["txn_ref"], []))])
    # BOM để Excel đọc đúng tiếng Việt
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="doi-soat-{r.get("day")}-{recon_id}.csv"'})


@admin_router.post("/check-pending", dependencies=[Depends(require_admin)])
async def check_pending_now():
    return await run_in_threadpool(reconcile.check_pending)


@admin_router.get("/{txn_ref}")
def get_payment(txn_ref: str):
    t = payments.get_txn(txn_ref)
    if not t:
        raise HTTPException(404, "Không tìm thấy giao dịch")
    return t


@admin_router.post("/{txn_ref}/check")
async def check_payment(txn_ref: str, request: Request, staff: dict = Depends(current_staff)):
    """Hỏi cổng trạng thái giao dịch ngay (khách báo đã trả mà đơn chưa cập nhật). Chỉ áp kết quả cổng xác nhận."""
    t = payments.get_txn(txn_ref)
    if not t:
        raise HTTPException(404, "Không tìm thấy giao dịch")
    if t["status"] == "pending":
        out = await run_in_threadpool(reconcile.check_one, t)
    else:
        st = await run_in_threadpool(reconcile.query, t)
        out = {"txn_ref": txn_ref, "state": st.state, "outcome": "checked", "detail": st.detail}
        if t["status"] == "failed" and st.state == "paid" and st.result:
            out["outcome"] = (await run_in_threadpool(payments.apply, t["provider"], st.result)).status
    audit.record(staff["username"], "payment.check", target=txn_ref, ip=audit.ip_of(request),
                 detail={"state": out["state"], "outcome": out["outcome"]})
    return {**out, "payment": payments.get_txn(txn_ref)}
