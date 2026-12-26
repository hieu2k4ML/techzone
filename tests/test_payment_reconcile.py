"""Đối soát thanh toán: VNPay querydr / MoMo query (chữ ký độc lập với code app), hỏi giao dịch treo, hết hạn, báo cáo ngày."""
import hashlib
import hmac
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, urlsplit

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.data_store import get_store
from app.main import app
from app.payments import gateways, reconcile, service
from tests.test_checkout import login, mk_product
from tests.test_payments import VNP_SECRET, place

client = TestClient(app)
QUERY_URL = "https://sandbox.vnpayment.vn/merchant_webapi/api/transaction"


class FakeGateway:
    """Thay httpx.post: trả lời querydr VNPay / query MoMo theo bảng `answers` (txn_ref -> trạng thái)."""

    def __init__(self) -> None:
        self.answers: dict[str, dict] = {}
        self.sent: list[tuple[str, dict]] = []

    def __call__(self, url, json, timeout):
        self.sent.append((url, json))
        gw = self

        class Resp:
            def json(self):
                return gw.reply(url, json)
        return Resp()

    def reply(self, url, body):
        if url.endswith("/create"):  # MoMo tạo giao dịch
            return {"resultCode": 0, "payUrl": f"https://test-payment.momo.vn/pay?o={body['orderId']}"}
        if url == QUERY_URL:
            ref = body["vnp_TxnRef"]
            a = self.answers.get(ref)
            if a is None:
                return {"vnp_ResponseCode": "91", "vnp_Message": "Not found"}
            return vnpay_query_response(ref, a["amount"], a["status"], secret=a.get("secret", VNP_SECRET))
        ref = body["orderId"]
        a = self.answers.get(ref)
        if a is None:
            return {"resultCode": 42, "message": "Không tìm thấy", "orderId": ref}
        return {"partnerCode": "MOMOTEST", "orderId": ref, "requestId": body["requestId"], "amount": a["amount"],
                "transId": 99887766, "resultCode": a["status"], "message": "msg", "payType": "qr"}


def vnpay_query_response(ref: str, amount: int, status: str, secret: str = VNP_SECRET) -> dict:
    d = {"vnp_ResponseId": "r1", "vnp_Command": "querydr", "vnp_ResponseCode": "00", "vnp_Message": "QueryDR Success",
         "vnp_TmnCode": "TESTTMN1", "vnp_TxnRef": ref, "vnp_Amount": str(amount * 100), "vnp_BankCode": "NCB",
         "vnp_PayDate": "20261128101500", "vnp_TransactionNo": "14599999", "vnp_TransactionType": "01",
         "vnp_TransactionStatus": status, "vnp_OrderInfo": "Thanh toan", "vnp_PromotionCode": "", "vnp_PromotionAmount": ""}
    raw = "|".join(d[k] for k in ("vnp_ResponseId", "vnp_Command", "vnp_ResponseCode", "vnp_Message", "vnp_TmnCode", "vnp_TxnRef",
                                  "vnp_Amount", "vnp_BankCode", "vnp_PayDate", "vnp_TransactionNo", "vnp_TransactionType",
                                  "vnp_TransactionStatus", "vnp_OrderInfo", "vnp_PromotionCode", "vnp_PromotionAmount"))
    d["vnp_SecureHash"] = hmac.new(secret.encode(), raw.encode(), hashlib.sha512).hexdigest()
    return d


@pytest.fixture
def fake(monkeypatch):
    s = get_settings()
    for k, v in {"vnpay_tmn_code": "TESTTMN1", "vnpay_hash_secret": VNP_SECRET, "momo_partner_code": "MOMOTEST",
                 "momo_access_key": "access-key", "momo_secret_key": "secret-key", "payment_sandbox": False,
                 "payment_check_after_minutes": 0, "payment_reconcile_interval_seconds": 60}.items():
        monkeypatch.setattr(s, k, v)
    f = FakeGateway()
    monkeypatch.setattr(gateways.httpx, "post", f)
    return f


def queries(f: FakeGateway, ref: str) -> list[dict]:
    return [b for u, b in f.sent if b.get("vnp_TxnRef") == ref or (u.endswith("/query") and b.get("orderId") == ref)]


def test_vnpay_querydr_request_is_signed_with_original_create_date(fake):
    o = place(mk_product(1_500_000), login())
    ref = o["payment_start"]["txn_ref"]
    pay_q = dict(parse_qsl(urlsplit(o["payment_start"]["payment_url"]).query))
    txn = service.get_txn(ref)
    assert txn["gateway_created"] == pay_q["vnp_CreateDate"]
    reconcile.query(txn)
    (body,) = queries(fake, ref)
    assert body["vnp_Command"] == "querydr" and body["vnp_TransactionDate"] == pay_q["vnp_CreateDate"]
    raw = "|".join(str(body[k]) for k in ("vnp_RequestId", "vnp_Version", "vnp_Command", "vnp_TmnCode", "vnp_TxnRef",
                                          "vnp_TransactionDate", "vnp_CreateDate", "vnp_IpAddr", "vnp_OrderInfo"))
    assert body["vnp_SecureHash"] == hmac.new(VNP_SECRET.encode(), raw.encode(), hashlib.sha512).hexdigest()
    assert len(body["vnp_RequestId"]) <= 32


def test_vnpay_query_response_signature_checked(fake):
    g = service.gateway("vnpay")
    txn = {"txn_ref": "DH1PAAAA", "created_at": "2026-11-28T03:00:00+00:00"}
    assert g.parse_query(txn, vnpay_query_response("DH1PAAAA", 1000, "00")).state == "paid"
    assert g.parse_query(txn, vnpay_query_response("DH1PAAAA", 1000, "00", secret="sai")).state == "error"
    forged = {**vnpay_query_response("DH1PAAAA", 1000, "02"), "vnp_TransactionStatus": "00"}
    assert g.parse_query(txn, forged).state == "error"
    assert g.parse_query(txn, vnpay_query_response("DH1PAAAA", 1000, "01")).state == "pending"
    assert g.parse_query(txn, {"vnp_ResponseCode": "91"}).state == "not_found"
    assert g.parse_query(txn, {"vnp_ResponseCode": "97"}).state == "error"


def test_missed_ipn_is_recovered_by_check_pending(fake):
    o = place(mk_product(1_500_000), login())
    ref = o["payment_start"]["txn_ref"]
    fake.answers[ref] = {"amount": 1_500_000, "status": "00"}
    out = reconcile.check_pending(limit=500)
    mine = [i for i in out["items"] if i["txn_ref"] == ref]
    assert mine and mine[0]["outcome"] == "paid"
    order = get_store().get_order(o["order_id"])
    assert order["payment_status"] == "paid" and order["payment_provider_txn"] == "14599999"
    t = service.get_txn(ref)
    assert t["status"] == "paid" and t["check_count"] == 1 and t["check_state"] == "paid"
    # IPN đến muộn sau khi đối soát đã ghi nhận: không ghi nhận lần nữa
    from tests.test_payments import vnpay_result
    assert client.get("/payments/vnpay/ipn", params=vnpay_result(ref, 1_500_000)).json()["RspCode"] == "02"


def test_query_with_wrong_amount_is_not_accepted(fake):
    o = place(mk_product(1_500_000), login())
    ref = o["payment_start"]["txn_ref"]
    fake.answers[ref] = {"amount": 15_000, "status": "00"}
    r = reconcile.check_one(service.get_txn(ref))
    assert r["outcome"] == "amount_mismatch"
    assert get_store().get_order(o["order_id"])["payment_status"] == "awaiting_payment"


def test_recently_checked_txn_is_not_queried_again(fake):
    o = place(mk_product(900_000), login())
    ref = o["payment_start"]["txn_ref"]
    reconcile.check_pending(limit=500)
    reconcile.check_pending(limit=500)
    assert len(queries(fake, ref)) == 1  # chưa tới chu kỳ hỏi lại
    assert service.get_txn(ref)["status"] == "pending"  # chưa hết hạn: chưa đóng


def test_abandoned_txn_expires_after_deadline(fake, monkeypatch):
    o = place(mk_product(900_000), login())
    ref = o["payment_start"]["txn_ref"]
    monkeypatch.setattr(get_settings(), "payment_expire_grace_minutes", -60)  # coi như đã quá hạn
    r = reconcile.check_one(service.get_txn(ref))
    assert r["outcome"] == "expired"
    t = service.get_txn(ref)
    assert t["status"] == "failed" and t["result_code"] == "expired"
    assert get_store().get_order(o["order_id"])["payment_status"] == "awaiting_payment"  # khách vẫn thanh toán lại được


def test_suspicious_pending_is_not_expired(fake, monkeypatch):
    o = place(mk_product(900_000), login())
    ref = o["payment_start"]["txn_ref"]
    fake.answers[ref] = {"amount": service.get_txn(ref)["amount"], "status": "07"}  # nghi ngờ gian lận: để nhân viên xem
    monkeypatch.setattr(get_settings(), "payment_expire_grace_minutes", -60)
    assert reconcile.check_one(service.get_txn(ref))["outcome"] == "waiting"
    assert service.get_txn(ref)["status"] == "pending"


def test_momo_query(fake):
    o = place(mk_product(2_000_000), login(), "momo")
    ref = o["payment_start"]["txn_ref"]
    total = service.get_txn(ref)["amount"]
    fake.answers[ref] = {"amount": total, "status": 1000}
    assert reconcile.check_one(service.get_txn(ref))["outcome"] == "waiting"
    (body,) = [b for u, b in fake.sent if u == "https://test-payment.momo.vn/v2/gateway/api/query"]
    raw = f"accessKey=access-key&orderId={ref}&partnerCode=MOMOTEST&requestId={body['requestId']}"
    assert body["signature"] == hmac.new(b"secret-key", raw.encode(), hashlib.sha256).hexdigest()
    fake.answers[ref]["status"] = 0
    assert reconcile.check_one(service.get_txn(ref))["outcome"] == "paid"
    assert get_store().get_order(o["order_id"])["payment_provider_txn"] == "99887766"
    g = service.gateway("momo")
    assert g.parse_query({"txn_ref": ref}, {"resultCode": 1006, "orderId": ref, "amount": 1}).state == "failed"
    assert g.parse_query({"txn_ref": ref}, {"resultCode": 99, "orderId": ref}).state == "error"


def _today():
    from app.payments.gateways import VN_TZ
    return datetime.now(VN_TZ).date()


def test_daily_report_finds_and_fixes_issues(fake):
    repo = service.get_repo()
    # (a) giao dịch đã trả nhưng đơn chưa cập nhật (server lỗi giữa chừng)
    a = place(mk_product(1_000_000), login())
    ra = a["payment_start"]["txn_ref"]
    amt_a = service.get_txn(ra)["amount"]
    repo.settle(ra, "paid", {"provider_txn_id": "111", "result_code": "00", "message": "ok", "raw": {}})
    fake.answers[ra] = {"amount": amt_a, "status": "00"}
    # (b) đơn ghi đã trả nhưng cổng không xác nhận
    b = place(mk_product(1_200_000), login())
    rb = b["payment_start"]["txn_ref"]
    from tests.test_payments import vnpay_result
    client.get("/payments/vnpay/ipn", params=vnpay_result(rb, service.get_txn(rb)["amount"]))
    fake.answers[rb] = {"amount": service.get_txn(rb)["amount"], "status": "02"}
    # (c) ghi nhận thất bại nhưng cổng nói đã trừ tiền
    c = place(mk_product(1_300_000), login())
    rc = c["payment_start"]["txn_ref"]
    client.get("/payments/vnpay/ipn", params=vnpay_result(rc, service.get_txn(rc)["amount"], code="24"))
    assert service.get_txn(rc)["status"] == "failed"
    fake.answers[rc] = {"amount": service.get_txn(rc)["amount"], "status": "00"}

    r = client.post("/admin/payments/reconciliations", json={"day": _today().isoformat(), "verify": True})
    assert r.status_code == 201, r.text
    rep = r.json()
    by = {(i["txn_ref"], i["kind"]): i for i in rep["issues"]}
    assert by[(ra, "order_not_updated")]["fixed"]
    assert get_store().get_order(a["order_id"])["payment_status"] == "paid"
    assert by[(rb, "gateway_not_paid")]["severity"] == "high" and not by[(rb, "gateway_not_paid")]["fixed"]
    assert by[(rc, "late_success")]["fixed"] and get_store().get_order(c["order_id"])["payment_status"] == "paid"
    assert rep["status"] == "issues" and rep["recon_id"].startswith("RC")
    assert {t["txn_ref"] for t in rep["rows"]} >= {ra, rb, rc}

    assert any(x["recon_id"] == rep["recon_id"] and "rows" not in x for x in client.get("/admin/payments/reconciliations").json())
    csv = client.get(f"/admin/payments/reconciliations/{rep['recon_id']}/csv")
    assert csv.status_code == 200 and csv.text.startswith("﻿txn_ref,") and "gateway_not_paid" in csv.text
    # báo cáo tự động chỉ tính báo cáo của hệ thống
    assert not reconcile.has_report(_today())


def test_staff_check_endpoint(fake):
    o = place(mk_product(700_000), login())
    ref = o["payment_start"]["txn_ref"]
    fake.answers[ref] = {"amount": service.get_txn(ref)["amount"], "status": "00"}
    r = client.post(f"/admin/payments/{ref}/check").json()
    assert r["outcome"] == "paid" and r["payment"]["status"] == "paid"
    items = client.get("/admin/payments", params={"status": "paid"}).json()["items"]
    assert any(i["txn_ref"] == ref and "raw" not in i for i in items)
    assert client.post("/admin/payments/KHONGCO/check").status_code == 404


def test_sandbox_txn_only_expires(monkeypatch):
    s = get_settings()
    for k in ("vnpay_tmn_code", "vnpay_hash_secret", "momo_partner_code"):
        monkeypatch.setattr(s, k, "")
    monkeypatch.setattr(s, "payment_sandbox", True)
    ref = place(mk_product(800_000), login())["payment_start"]["txn_ref"]
    assert reconcile.check_one(service.get_txn(ref))["outcome"] == "waiting"
    monkeypatch.setattr(s, "payment_expire_grace_minutes", -60)
    assert reconcile.check_one(service.get_txn(ref))["outcome"] == "expired"


def test_report_due_after_report_hour(monkeypatch):
    monkeypatch.setattr(get_settings(), "payment_report_hour", 0)
    day = reconcile.report_due()
    assert day == _today() - timedelta(days=1)
    reconcile.build_report(day, verify=False)
    assert reconcile.report_due() is None
