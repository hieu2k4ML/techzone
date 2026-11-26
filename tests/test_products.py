"""Danh mục sản phẩm: repo (bộ nhớ/PostgreSQL), API quản lý trong dashboard, bot thấy thay đổi ngay.
Kho bộ nhớ dùng chung cả phiên test: chỉ sửa sản phẩm do chính test tạo (mã TEST-*)."""
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth import current_staff
from app.data_store import get_store
from app.main import app
from app.products import MemoryProductRepo, seed_products
from app.tools.base import ToolContext
from app.tools.product_tools import get_product, search_products

client = TestClient(app)
STAFF = {"username": "nv01", "name": "Nhân viên", "role": "staff", "active": True, "created_at": "2026-01-01T00:00:00+00:00"}


def _new(sku=None, **kw) -> dict:
    sku = sku or f"TEST-{uuid.uuid4().hex[:6].upper()}"
    body = {"sku": sku, "name": "Tai nghe Zyxwv Test", "category": "audio", "brand": "Zyxwv", "price": 1_500_000,
            "specs": {"driver": "40mm"}, "warranty_months": 12, "stock": {"Hà Nội": 5}, "description": "Hàng test", **kw}
    r = client.post("/admin/products", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_seeded_from_json():
    seed = seed_products()
    assert seed and seed[0]["sku"] in get_store().products
    repo = MemoryProductRepo([{**seed[0]}])
    assert repo.get(seed[0]["sku"])["active"] is True and repo.list()[0]["price"] == seed[0]["price"]


def test_create_update_and_bot_sees_changes():
    p = _new()
    sku = p["sku"]
    assert p["active"] and p["updated_by"] == "admin"
    ctx = ToolContext(customer_id=None)
    assert any(x["sku"] == sku for x in search_products(ctx, "zyxwv", None, None)["products"])

    r = client.patch(f"/admin/products/{sku.lower()}", json={"price": 1_290_000, "stock": {"Hà Nội": 0, "Đà Nẵng": 2}})
    assert r.status_code == 200 and r.json()["price"] == 1_290_000
    assert get_product(ctx, sku)["price"] == 1_290_000  # cache danh mục làm mới ngay sau khi sửa

    # trùng mã
    assert client.post("/admin/products", json={**p, "sku": sku}).status_code == 409

    # ngừng bán: bot không tìm thấy, không bán được, nhưng vẫn tra cứu được cho đơn cũ
    assert client.patch(f"/admin/products/{sku}", json={"active": False}).json()["active"] is False
    assert not any(x["sku"] == sku for x in search_products(ctx, "zyxwv", None, None)["products"])
    assert get_product(ctx, sku)["discontinued"] is True
    assert sku not in {x["sku"] for x in client.get("/products").json()}
    assert sku in {x["sku"] for x in client.get("/admin/products").json()}
    r = client.post("/admin/orders", json={"customer_phone": "0939910620", "items": [{"sku": sku, "qty": 1}],
                                           "shipping_address": "1 Tràng Tiền, Hà Nội"})
    assert r.status_code == 400 and "ngừng kinh doanh" in r.json()["detail"]


def test_staff_only_updates_stock():
    sku = _new()["sku"]
    admin = app.dependency_overrides[current_staff]
    app.dependency_overrides[current_staff] = lambda: STAFF
    try:
        assert client.patch(f"/admin/products/{sku}", json={"stock": {"Hà Nội": 9}}).json()["stock"] == {"Hà Nội": 9}
        assert client.patch(f"/admin/products/{sku}", json={"price": 1}).status_code == 403
        assert client.post("/admin/products", json={"sku": "TEST-NV", "name": "x x", "category": "audio", "price": 1}).status_code == 403
    finally:
        app.dependency_overrides[current_staff] = admin
    assert client.patch(f"/admin/products/{sku}", json={"stock": {"Hà Nội": -1}}).status_code == 422
    assert client.patch("/admin/products/KHONG-CO", json={"stock": {"Hà Nội": 1}}).status_code == 404
    assert client.patch(f"/admin/products/{sku}", json={}).status_code == 422


def test_semantic_cache_version_follows_catalog():
    from app.semantic_cache import knowledge_version
    before = knowledge_version("support")
    _new()
    assert knowledge_version("support") != before
    assert knowledge_version("guide") == knowledge_version("guide")


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="Chưa đặt TEST_DATABASE_URL")
def test_postgres_repo():
    from app.persistence import connect_postgres

    p = connect_postgres(os.environ["TEST_DATABASE_URL"])
    sku = f"TEST-{uuid.uuid4().hex[:6].upper()}"
    try:
        assert p.products.list()  # đã nạp từ data/products.json
        v0 = p.products.version()
        row = p.products.create({"sku": sku, "name": "Test", "category": "audio", "brand": "B", "price": 100,
                                 "specs": {"a": "b"}, "stock": {"Hà Nội": 1}}, by="test")
        assert row["specs"] == {"a": "b"} and row["active"] and p.products.version() != v0
        with pytest.raises(ValueError):
            p.products.create({"sku": sku, "name": "x", "category": "audio", "price": 1})
        row = p.products.update(sku, {"price": 200, "stock": {"Hà Nội": 0}, "active": False, "bogus": 1}, by="test")
        assert row["price"] == 200 and row["stock"] == {"Hà Nội": 0} and not row["active"]
        assert sku not in {x["sku"] for x in p.products.list()}
        assert sku in {x["sku"] for x in p.products.list(include_inactive=True)}
    finally:
        with p.pool.connection() as conn:
            conn.execute("DELETE FROM products WHERE sku = %s", (sku,))
        p.close()
