"""Cổng thanh toán online: chữ ký VNPay / MoMo, ghi nhận đúng một lần, số tiền, trả trùng, tiền về sau khi huỷ, cổng thử nghiệm."""
import hashlib
import hmac
from urllib.parse import parse_qsl, urlsplit

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.data_store import get_store
from app.main import app
from app.payments import gateways, service
from tests.test_checkout import body, login, mk_product

client = TestClient(app)
VNP_SECRET = "TESTSECRETVNPAY0123456789ABCDEF"


@pytest.fixture
def vnpay(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "vnpay_tmn_code", "TESTTMN1")
    monkeypatch.setattr(s, "vnpay_hash_secret", VNP_SECRET)
    monkeypatch.setattr(s, "payment_sandbox", False)


@pytest.fixture
def momo(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "momo_partner_code", "MOMOTEST")
    monkeypatch.setattr(s, "momo_access_key", "access-key")
    monkeypatch.setattr(s, "momo_secret_key", "secret-key")
    sent = {}

    class Resp:
        def json(self):
            return {"resultCode": 0, "payUrl": f"https://test-payment.momo.vn/pay?o={sent['body']['orderId']}"}

    def fake_post(url, json, timeout):
        sent["body"] = json
        return Resp()

    monkeypatch.setattr(gateways.httpx, "post", fake_post)
    return sent


@pytest.fixture
def sandbox(monkeypatch):
    s = get_settings()
    for k in ("vnpay_tmn_code", "vnpay_hash_secret", "momo_partner_code"):
        monkeypatch.setattr(s, k, "")
    monkeypatch.setattr(s, "payment_sandbox", True)


def vnpay_result(txn_ref: str, amount: int, code: str = "00", secret: str = VNP_SECRET, **extra) -> dict:
    """Tham số VNPay gửi về return URL / IPN, ký như VNPay."""
    p = {"vnp_Amount": str(amount * 100), "vnp_BankCode": "NCB", "vnp_BankTranNo": "", "vnp_CardType": "ATM",
         "vnp_OrderInfo": "Thanh toan don hang", "vnp_PayDate": "20261128101500", "vnp_ResponseCode": code,
         "vnp_TmnCode": "TESTTMN1", "vnp_TransactionNo": "14512345", "vnp_TransactionStatus": "00" if code == "00" else "02",
         "vnp_TxnRef": txn_ref, **extra}
    p["vnp_SecureHash"] = gateways.VNPay("TESTTMN1", secret, "").sign(p)
    return p


def place(sku: str, h: dict, method: str = "vnpay", qty: int = 1) -> dict:
    r = client.post("/customer/orders", json=body(sku, qty, payment_method=method), headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_vnpay_url_is_signed(vnpay):
    sku, h = mk_product(1_500_000), login()
    o = place(sku, h)
    assert o["payment_status"] == "awaiting_payment" and "bank" not in o
    start = o["payment_start"]
    url = urlsplit(start["payment_url"])
    assert url.netloc == "sandbox.vnpayment.vn"
    q = dict(parse_qsl(url.query, keep_blank_values=True))
    sig = q.pop("vnp_SecureHash")
    assert q["vnp_Amount"] == "150000000" and q["vnp_TxnRef"] == start["txn_ref"] and q["vnp_TxnRef"].startswith(o["order_id"])
    assert q["vnp_ReturnUrl"] == "http://localhost:8000/payments/vnpay/return" and q["vnp_IpAddr"] == "127.0.0.1"
    assert q["vnp_OrderInfo"].isascii() and len(q["vnp_CreateDate"]) == 14
    # chữ ký = HMAC-SHA512 trên query string đã sắp xếp (độc lập với code của app)
    from urllib.parse import quote_plus
    raw = "&".join(f"{k}={quote_plus(v)}" for k, v in sorted(q.items()))
    assert sig == hmac.new(VNP_SECRET.encode(), raw.encode(), hashlib.sha512).hexdigest()
    assert o["payment"]["status"] == "pending"


def test_vnpay_ipn_marks_paid_once(vnpay):
    sku, h = mk_product(1_500_000), login()
    o = place(sku, h)
    ref = o["payment_start"]["txn_ref"]
    # sai chữ ký / sai số tiền / sai mã giao dịch
    assert client.get("/payments/vnpay/ipn", params=vnpay_result(ref, 1_500_000, secret="sai")).json()["RspCode"] == "97"
    assert client.get("/payments/vnpay/ipn", params=vnpay_result(ref + "X", 1_500_000)).json()["RspCode"] == "01"
    good = vnpay_result(ref, 1_500_000)
    tampered = {**good, "vnp_Amount": "100"}
    assert client.get("/payments/vnpay/ipn", params=tampered).json()["RspCode"] == "97"
    assert get_store().get_order(o["order_id"])["payment_status"] == "awaiting_payment"

    assert client.get("/payments/vnpay/ipn", params=good).json() == {"RspCode": "00", "Message": "Confirm Success"}
    order = get_store().get_order(o["order_id"])
    assert order["payment_status"] == "paid" and order["payment_method"] == "vnpay" and order["payment_provider_txn"] == "14512345"
    events = [e["event"] for e in order["tracking_events"]]
    # IPN gửi lại + trình duyệt quay về return URL: không ghi nhận lần nữa
    assert client.get("/payments/vnpay/ipn", params=good).json()["RspCode"] == "02"
    r = client.get("/payments/vnpay/return", params=good, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"http://localhost:3000/checkout/result?order={o['order_id']}&txn={ref}"
    assert [e["event"] for e in get_store().get_order(o["order_id"])["tracking_events"]] == events
    view = client.get(f"/customer/orders/{o['order_id']}", headers=h).json()
    assert view["payment"]["status"] == "paid"
    # đã trả tiền: không tạo thanh toán mới, giao hàng được
    assert client.post(f"/customer/orders/{o['order_id']}/pay", json={"provider": "vnpay"}, headers=h).status_code == 409
    assert client.patch(f"/admin/orders/{o['order_id']}", json={"status": "shipping", "carrier": "GHN"}).status_code == 200


def test_vnpay_wrong_amount_with_valid_signature_is_rejected(vnpay):
    sku, h = mk_product(1_500_000), login()
    o = place(sku, h)
    r = client.get("/payments/vnpay/ipn", params=vnpay_result(o["payment_start"]["txn_ref"], 15_000))
    assert r.json()["RspCode"] == "04"
    assert get_store().get_order(o["order_id"])["payment_status"] == "awaiting_payment"


def test_vnpay_failed_then_retry(vnpay):
    sku, h = mk_product(1_500_000), login()
    o = place(sku, h)
    ref = o["payment_start"]["txn_ref"]
    r = client.get("/payments/vnpay/return", params=vnpay_result(ref, 1_500_000, code="24"), follow_redirects=False)
    assert r.status_code == 303 and "order=" in r.headers["location"]
    view = client.get(f"/customer/orders/{o['order_id']}", headers=h).json()
    assert view["payment_status"] == "awaiting_payment" and view["payment"]["status"] == "failed"
    assert view["payment"]["message"] == "Khách huỷ giao dịch"
    # khách bấm thanh toán lại: giao dịch mới
    again = client.post(f"/customer/orders/{o['order_id']}/pay", json={"provider": "vnpay"}, headers=h).json()
    assert again["txn_ref"] != ref
    client.get("/payments/vnpay/ipn", params=vnpay_result(again["txn_ref"], 1_500_000))
    view = client.get(f"/customer/orders/{o['order_id']}", headers=h).json()
    assert view["payment_status"] == "paid" and view["payment"]["attempts"] == 2
    # người khác không tạo thanh toán cho đơn này được
    assert client.post(f"/customer/orders/{o['order_id']}/pay", json={"provider": "vnpay"}, headers=login()).status_code == 404


def test_double_payment_opens_refund_ticket(vnpay):
    sku, h = mk_product(1_500_000), login()
    o = place(sku, h)
    first = o["payment_start"]["txn_ref"]
    second = client.post(f"/customer/orders/{o['order_id']}/pay", json={"provider": "vnpay"}, headers=h).json()["txn_ref"]
    client.get("/payments/vnpay/ipn", params=vnpay_result(first, 1_500_000))
    assert client.get("/payments/vnpay/ipn", params=vnpay_result(second, 1_500_000)).json()["RspCode"] == "00"
    assert get_store().get_order(o["order_id"])["payment_txn"] == first
    tickets = [t for t in get_store().list_tickets() if t.get("type") == "payment_duplicate" and t.get("order_id") == o["order_id"]]
    assert len(tickets) == 1 and second in tickets[0]["summary"]


def test_payment_after_cancel_is_refunded(vnpay):
    sku, h = mk_product(1_500_000), login()
    o = place(sku, h)
    r = client.post(f"/customer/orders/{o['order_id']}/cancel", json={}, headers=h).json()
    assert r["refund"] is None  # chưa trả tiền
    client.get("/payments/vnpay/ipn", params=vnpay_result(o["payment_start"]["txn_ref"], 1_500_000))
    order = get_store().get_order(o["order_id"])
    assert order["status"] == "cancelled" and order["payment_status"] == "paid"
    refunds = [x for x in get_store().list_refund_requests(2000) if x["order_id"] == o["order_id"]]
    assert len(refunds) == 1 and refunds[0]["amount"] == 1_500_000


def test_momo_flow(momo):
    sku, h = mk_product(2_000_000), login()
    o = place(sku, h, "momo")
    sent = momo["body"]
    assert o["payment_start"]["payment_url"].startswith("https://test-payment.momo.vn/")
    assert sent["amount"] == 2_000_000 and sent["ipnUrl"] == "http://localhost:8000/payments/momo/ipn"
    raw = (f"accessKey=access-key&amount=2000000&extraData=&ipnUrl={sent['ipnUrl']}&orderId={sent['orderId']}"
           f"&orderInfo={sent['orderInfo']}&partnerCode=MOMOTEST&redirectUrl={sent['redirectUrl']}"
           f"&requestId={sent['requestId']}&requestType=captureWallet")
    assert sent["signature"] == hmac.new(b"secret-key", raw.encode(), hashlib.sha256).hexdigest()

    result = {"partnerCode": "MOMOTEST", "orderId": sent["orderId"], "requestId": sent["requestId"], "amount": 2_000_000,
              "orderInfo": sent["orderInfo"], "orderType": "momo_wallet", "transId": 4088878653, "resultCode": 0,
              "message": "Thành công.", "payType": "qr", "responseTime": 1764300000000, "extraData": ""}
    result["signature"] = gateways.MoMo("MOMOTEST", "access-key", "secret-key", "").sign_result(result)
    assert client.post("/payments/momo/ipn", json={**result, "amount": 1000}).status_code == 400  # sửa số tiền: sai chữ ký
    assert client.post("/payments/momo/ipn", json=result).status_code == 204
    order = get_store().get_order(o["order_id"])
    assert order["payment_status"] == "paid" and order["payment_method"] == "momo" and order["payment_provider_txn"] == "4088878653"
    # redirect GET (giá trị dạng chuỗi) sau IPN: chữ ký vẫn đúng, không ghi nhận lại
    r = client.get("/payments/momo/return", params={k: str(v) for k, v in result.items()}, follow_redirects=False)
    assert r.status_code == 303 and "error" not in r.headers["location"]


def test_momo_amount_limit(momo):
    sku = mk_product(26_000_000)
    r = client.post("/shop/quote", json={"items": [{"sku": sku, "qty": 2}], "city": "Hà Nội", "payment_method": "momo"})
    assert r.status_code == 409 and "50.000.000" in r.json()["detail"]
    q = client.post("/shop/quote", json={"items": [{"sku": sku, "qty": 2}], "city": "Hà Nội", "payment_method": "bank_transfer"}).json()
    assert q["online_available"]["momo"] is False


def test_disabled_gateway(monkeypatch):
    s = get_settings()
    for k in ("vnpay_tmn_code", "momo_partner_code"):
        monkeypatch.setattr(s, k, "")
    monkeypatch.setattr(s, "payment_sandbox", False)
    assert client.get("/shop/options").json()["online"]["vnpay"]["available"] is False
    r = client.post("/shop/quote", json={"items": [{"sku": mk_product(), "qty": 1}], "city": "Hà Nội", "payment_method": "vnpay"})
    assert r.status_code == 409 and "chưa được bật" in r.json()["detail"]
    # kết quả giả mạo gửi vào khi cổng tắt
    assert client.get("/payments/vnpay/ipn", params=vnpay_result("DH1P1", 1000)).json()["RspCode"] == "97"


def test_sandbox_gateway(sandbox):
    sku, h = mk_product(800_000), login()
    o = place(sku, h, "momo")
    start = o["payment_start"]
    assert start["sandbox"] and start["payment_url"] == f"http://localhost:3000/checkout/sandbox?txn={start['txn_ref']}"
    ref = start["txn_ref"]
    assert client.get(f"/payments/sandbox/{ref}", headers=login()).status_code == 404  # giao dịch của khách khác
    info = client.get(f"/payments/sandbox/{ref}", headers=h).json()
    assert info["amount"] == 830_000 and info["provider_label"] == "Ví MoMo"
    r = client.post(f"/payments/sandbox/{ref}/complete", json={"success": True}, headers=h).json()
    assert r["status"] == "paid"
    order = get_store().get_order(o["order_id"])
    assert order["payment_status"] == "paid" and "(thử nghiệm)" in order["tracking_events"][-1]["event"]


def test_sandbox_txn_unusable_when_sandbox_turned_off(sandbox, monkeypatch):
    sku, h = mk_product(800_000), login()
    ref = place(sku, h)["payment_start"]["txn_ref"]
    monkeypatch.setattr(get_settings(), "payment_sandbox", False)
    assert client.post(f"/payments/sandbox/{ref}/complete", json={"success": True}, headers=h).status_code == 404
    assert service.sandbox_complete(ref, True).status == "not_found"


def test_ascii_order_info():
    assert gateways.ascii_text("Thanh toán đơn #DH10023 tại TechZone!") == "Thanh toan don  DH10023 tai TechZone"
