"""Khách tự đặt hàng trên website: báo giá, giữ hàng, chống đặt trùng, huỷ đơn hoàn kho, chuyển khoản."""
import itertools
import random
import threading

import pytest
from fastapi.testclient import TestClient

from app.data_store import get_store
from app.main import app
from app.persistence import get_persistence
from app.products import OutOfStock

client = TestClient(app)
_seq = itertools.count(random.randint(100, 900) * 10)


def mk_product(price: int = 500_000, stock: dict | None = None, category: str = "accessory") -> str:
    sku = f"TS-CHK-{next(_seq)}"
    get_persistence().products.create({"sku": sku, "name": f"Sản phẩm thử {sku}", "category": category, "brand": "Test",
                                       "price": price, "specs": {}, "warranty_months": 12,
                                       "stock": stock if stock is not None else {"Hà Nội": 5, "TP. Hồ Chí Minh": 0, "Đà Nẵng": 2},
                                       "description": ""})
    get_store().invalidate_products()
    return sku


def stock_of(sku: str) -> dict:
    return get_persistence().products.get(sku)["stock"]


def login() -> dict:
    n = next(_seq)
    r = client.post("/customer/register", json={"name": "Khách Đặt Hàng", "phone": f"09{n:08d}"[-10:], "password": "matkhau123"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def body(sku: str, qty: int = 1, **kw) -> dict:
    return {"items": [{"sku": sku, "qty": qty}], "city": "Hà Nội", "delivery": "standard", "payment_method": "COD",
            "recipient_name": "Nguyễn Văn A", "recipient_phone": "0912345678", "address": "12 Tràng Tiền, Hoàn Kiếm", **kw}


def test_shop_lists_products_with_stock():
    sku = mk_product()
    items = {p["sku"]: p for p in client.get("/shop/products").json()}
    assert items[sku]["in_stock"] == 7 and items[sku]["orderable"]
    assert client.get(f"/shop/products/{sku.lower()}").json()["stock"]["Hà Nội"] == 5
    assert client.get("/shop/products/KHONG-CO").status_code == 404
    assert client.get("/shop/options").json()["cod_max"] == 50_000_000


def test_quote_shipping_rules():
    cheap, dear = mk_product(400_000), mk_product(1_200_000)
    q = client.post("/shop/quote", json={"items": [{"sku": cheap, "qty": 1}], "city": "Hà Nội"}).json()
    assert (q["subtotal"], q["shipping_fee"], q["total"]) == (400_000, 30_000, 430_000)
    assert q["missing_for_free_shipping"] == 600_000 and q["express_available"] and q["eta_text"] == "1-2 ngày"
    assert "allocations" not in q
    q = client.post("/shop/quote", json={"items": [{"sku": dear, "qty": 1}], "city": "Hà Nội", "delivery": "express"}).json()
    assert q["shipping_fee"] == 25_000  # miễn phí tiêu chuẩn, chỉ cộng phụ phí giao nhanh
    # TP.HCM hết hàng: vẫn đặt được (xuất từ kho khác) nhưng không giao nhanh được
    q = client.post("/shop/quote", json={"items": [{"sku": cheap, "qty": 1}], "city": "TP. Hồ Chí Minh"}).json()
    assert not q["express_available"] and q["eta_text"] == "2-4 ngày làm việc"
    r = client.post("/shop/quote", json={"items": [{"sku": cheap, "qty": 1}], "city": "TP. Hồ Chí Minh", "delivery": "express"})
    assert r.status_code == 409 and "kho TP. Hồ Chí Minh" in r.json()["detail"]
    r = client.post("/shop/quote", json={"items": [{"sku": cheap, "qty": 8}], "city": "Hà Nội"})
    assert r.status_code == 409 and "chỉ còn 7" in r.json()["detail"]


def test_cod_limit():
    sku = mk_product(26_000_000)
    r = client.post("/shop/quote", json={"items": [{"sku": sku, "qty": 2}], "city": "Hà Nội", "payment_method": "COD"})
    assert r.status_code == 409 and "chuyển khoản" in r.json()["detail"]
    q = client.post("/shop/quote", json={"items": [{"sku": sku, "qty": 2}], "city": "Hà Nội", "payment_method": "bank_transfer"}).json()
    assert not q["cod_available"] and q["total"] == 52_000_000


def test_store_only_categories_not_orderable():
    sku = mk_product(category="gift_card")
    r = client.post("/shop/quote", json={"items": [{"sku": sku, "qty": 1}], "city": "Hà Nội"})
    assert r.status_code == 409 and "tại cửa hàng" in r.json()["detail"]


def test_place_order_reserves_stock_and_is_idempotent():
    sku, h = mk_product(), login()
    assert client.post("/customer/orders", json=body(sku)).status_code == 401
    r = client.post("/customer/orders", json=body(sku, 6, city="Đà Nẵng", checkout_id="chk_abc12345"), headers=h)
    assert r.status_code == 201, r.text
    o = r.json()
    assert o["status"] == "confirmed" and o["payment_status"] == "cod" and o["total"] == 3_000_000
    assert o["shipping_address"].endswith("Đà Nẵng") and o["created_by"] == "customer:web"
    assert "allocations" not in o and "bank" not in o
    assert stock_of(sku) == {"Hà Nội": 1, "TP. Hồ Chí Minh": 0, "Đà Nẵng": 0}  # 2 ở kho Đà Nẵng + 4 từ Hà Nội
    # Bấm đặt lần nữa (cùng checkout_id): trả về đơn cũ, không trừ kho thêm
    again = client.post("/customer/orders", json=body(sku, 6, city="Đà Nẵng", checkout_id="chk_abc12345"), headers=h).json()
    assert again["order_id"] == o["order_id"] and stock_of(sku)["Hà Nội"] == 1
    assert [x["order_id"] for x in client.get("/customer/orders", headers=h).json()] == [o["order_id"]]
    # Bot thấy đơn mới của khách
    assert get_store().get_order(o["order_id"])["customer_id"]
    r = client.post("/customer/orders", json=body(sku, 2), headers=h)
    assert r.status_code == 409 and "chỉ còn 1" in r.json()["detail"]


def test_cancel_restocks_and_blocks_others():
    sku, h, other = mk_product(), login(), login()
    o = client.post("/customer/orders", json=body(sku, 3), headers=h).json()
    assert stock_of(sku)["Hà Nội"] == 2
    assert client.post(f"/customer/orders/{o['order_id']}/cancel", json={}, headers=other).status_code == 404
    r = client.post(f"/customer/orders/{o['order_id']}/cancel", json={"reason": "Đổi ý"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["order"]["status"] == "cancelled" and r.json()["refund"] is None  # COD: không có gì để hoàn
    assert stock_of(sku)["Hà Nội"] == 5
    # Huỷ lại: không hoàn kho 2 lần
    client.post(f"/customer/orders/{o['order_id']}/cancel", json={}, headers=h)
    assert stock_of(sku)["Hà Nội"] == 5


def test_cannot_cancel_shipping_order():
    sku, h = mk_product(), login()
    o = client.post("/customer/orders", json=body(sku), headers=h).json()
    assert client.patch(f"/admin/orders/{o['order_id']}", json={"status": "shipping", "carrier": "GHN"}).status_code == 200
    r = client.post(f"/customer/orders/{o['order_id']}/cancel", json={}, headers=h)
    assert r.status_code == 409 and "từ chối nhận hàng" in r.json()["detail"]


def test_bank_transfer_flow():
    sku, h = mk_product(2_000_000), login()
    o = client.post("/customer/orders", json=body(sku, payment_method="bank_transfer"), headers=h).json()
    assert o["payment_status"] == "awaiting_payment" and o["bank"]["amount"] == 2_000_000
    assert o["bank"]["content"].startswith(o["order_id"])
    # Chưa nhận tiền thì không giao được
    r = client.patch(f"/admin/orders/{o['order_id']}", json={"status": "shipping", "carrier": "GHN"})
    assert r.status_code == 409 and "chưa nhận được tiền" in r.json()["detail"]
    paid = client.post(f"/admin/orders/{o['order_id']}/payment-received").json()
    assert paid["payment_status"] == "paid" and paid["payment_confirmed_by"] == "admin"
    assert client.post(f"/admin/orders/{o['order_id']}/payment-received").status_code == 409
    assert "bank" not in client.get(f"/customer/orders/{o['order_id']}", headers=h).json()
    assert client.patch(f"/admin/orders/{o['order_id']}", json={"status": "shipping", "carrier": "GHN"}).status_code == 200


def test_cancel_unpaid_transfer_creates_no_refund_but_paid_does():
    sku, h = mk_product(2_000_000), login()
    unpaid = client.post("/customer/orders", json=body(sku, payment_method="bank_transfer"), headers=h).json()
    assert client.post(f"/customer/orders/{unpaid['order_id']}/cancel", json={}, headers=h).json()["refund"] is None
    paid = client.post("/customer/orders", json=body(sku, payment_method="bank_transfer"), headers=h).json()
    client.post(f"/admin/orders/{paid['order_id']}/payment-received")
    refund = client.post(f"/customer/orders/{paid['order_id']}/cancel", json={}, headers=h).json()["refund"]
    assert refund and refund["amount"] == 2_000_000


def test_adjust_stock_is_atomic_and_thread_safe():
    sku = mk_product(stock={"Hà Nội": 10})
    repo = get_persistence().products
    with pytest.raises(OutOfStock):
        repo.adjust_stock([(sku, "Hà Nội", -3), (sku, "Hà Nội", -8)])
    assert stock_of(sku)["Hà Nội"] == 10  # không trừ phần nào
    ok = []

    def buy():
        try:
            repo.adjust_stock([(sku, "Hà Nội", -1)])
            ok.append(1)
        except OutOfStock:
            pass

    threads = [threading.Thread(target=buy) for _ in range(25)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(ok) == 10 and stock_of(sku)["Hà Nội"] == 0
