"""Tài khoản khách hàng, cổng quản trị, đăng ký admin bằng mã mời, đơn hàng do nhân viên tạo (LLM giả)."""
import pytest
from fastapi.testclient import TestClient

from app import llm
from app.config import get_settings
from app.main import app

client = TestClient(app)


@pytest.fixture
def fake_llm(monkeypatch):
    def structured(*, role, **kw):
        if role == "router":
            return {"intents": ["order_status"], "entities": {"order_id": None, "phone": None, "product_query": None,
                    "issue_description": None}, "sentiment": "neutral", "urgency": "normal", "wants_human": False,
                    "confidence": 0.9, "clarifying_question": None}
        return {"reply": "ok", "escalate": False, "escalate_reason": None, "policy_issues": []}

    def run_tool_loop(*, tools, ctx, **kw):
        # agent giả gọi tool liệt kê đơn thật để kiểm tra khách đăng nhập xem được đơn của mình
        tool = next(t for t in tools if t.name == "list_my_orders")
        return tool.run(ctx, {"phone": None}), []

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", run_tool_loop)


def register_customer(phone="0911222333", email="an@example.com", name="Nguyễn An"):
    r = client.post("/customer/register", json={"name": name, "phone": phone, "email": email, "password": "matkhau123"})
    assert r.status_code == 201, r.text
    return r.json()


def test_customer_register_login_and_isolation():
    out = register_customer()
    assert out["customer"]["customer_id"].startswith("C") and out["customer"]["phone"] == "0911222333"
    assert client.post("/customer/register", json={"name": "X", "phone": "0911222333", "password": "matkhau123"}).status_code == 409
    assert client.post("/customer/register", json={"name": "X", "phone": "0911000999", "email": "AN@example.com",
                                                   "password": "matkhau123"}).status_code == 409
    assert client.post("/customer/register", json={"name": "X", "phone": "123", "password": "matkhau123"}).status_code == 422

    # đăng nhập bằng SĐT (cả dạng +84) hoặc email
    for login in ("0911222333", "+84911222333", "an@example.com"):
        r = client.post("/customer/login", json={"login": login, "password": "matkhau123"})
        assert r.status_code == 200 and r.json()["customer"]["name"] == "Nguyễn An"
    assert client.post("/customer/login", json={"login": "0911222333", "password": "sai"}).status_code == 401

    token = out["access_token"]
    assert client.get("/customer/me", headers={"Authorization": f"Bearer {token}"}).json()["email"] == "an@example.com"
    assert client.get("/customer/me").status_code == 401


@pytest.mark.real_auth
def test_customer_token_cannot_open_dashboard():
    token = register_customer(phone="0911222444", email=None)["access_token"]
    assert client.get("/admin/stats", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_staff_creates_order_customer_sees_it_and_bot_reads_it(fake_llm):
    out = register_customer(phone="0911555666", email=None, name="Trần Bình")
    h = {"Authorization": f"Bearer {out['access_token']}"}
    assert client.get("/customer/orders", headers=h).json() == []

    r = client.post("/admin/orders", json={"customer_phone": "0911555666", "shipping_address": "12 Lê Lợi, Quận 1, TP.HCM",
                                           "items": [{"sku": "AU-APP-PRO2", "qty": 1}]})
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["order_id"].startswith("DH") and order["status"] == "confirmed" and order["created_by"] == "admin"
    assert order["total"] == order["subtotal"] + order["shipping_fee"]
    assert client.post("/admin/orders", json={"customer_phone": "0900000000", "shipping_address": "abcde",
                                              "items": [{"sku": "AU-APP-PRO2", "qty": 1}]}).status_code == 404
    assert client.post("/admin/orders", json={"customer_phone": "0911555666", "shipping_address": "abcde",
                                              "items": [{"sku": "KHONG-CO", "qty": 1}]}).status_code == 400

    oid = order["order_id"]
    assert client.patch(f"/admin/orders/{oid}", json={"status": "delivered"}).status_code == 409  # phải giao trước
    assert client.patch(f"/admin/orders/{oid}", json={"status": "shipping"}).status_code == 400   # thiếu đơn vị vận chuyển
    r = client.patch(f"/admin/orders/{oid}", json={"status": "shipping", "carrier": "GHN", "tracking_no": "GH123"})
    assert r.json()["status"] == "shipping" and r.json()["tracking_events"][-1]["event"].startswith("Đã bàn giao cho GHN")
    assert client.patch(f"/admin/orders/{oid}", json={"status": "delivered"}).json()["delivered_at"]

    mine = client.get("/customer/orders", headers=h).json()
    assert [o["order_id"] for o in mine] == [oid]
    assert any(o["order_id"] == oid for o in client.get("/admin/orders").json())
    assert any(c["phone"] == "0911555666" for c in client.get("/admin/customers").json())

    # Chat khi đã đăng nhập: bot biết khách là ai, tra được đơn mà không cần hỏi SĐT
    r = client.post("/customer/chat", json={"text": "đơn của tôi đâu"}, headers=h)
    assert r.status_code == 200 and r.json()["customer_id"] == out["customer"]["customer_id"]
    msgs = client.get("/customer/chat/messages", headers=h).json()
    assert msgs["user_id"] == f"cus_{out['customer']['customer_id']}"


@pytest.mark.real_auth
def test_admin_portal_and_invite_registration(monkeypatch):
    from app.auth import ensure_bootstrap_admin, hash_password
    from app.persistence import get_persistence
    p = get_persistence()
    ensure_bootstrap_admin(p.staff)
    if not p.staff.get_by_username("nv.portal"):
        p.staff.create("nv.portal", "NV Portal", "agent", hash_password("matkhau123"))

    # Cổng quản trị chỉ cho admin; cổng nhân viên cho cả hai
    assert client.post("/auth/login", json={"username": "nv.portal", "password": "matkhau123", "portal": "admin"}).status_code == 403
    assert client.post("/auth/login", json={"username": "nv.portal", "password": "matkhau123", "portal": "staff"}).status_code == 200
    assert client.post("/auth/login", json={"username": "admin", "password": "admin-password-for-tests", "portal": "admin"}).status_code == 200

    body = {"username": "sep.moi", "name": "Sếp Mới", "password": "matkhau123", "invite_code": "MOI-123"}
    monkeypatch.setattr(get_settings(), "admin_invite_code", "")
    assert client.post("/auth/admin/register", json=body).status_code == 403          # chưa bật mã mời
    monkeypatch.setattr(get_settings(), "admin_invite_code", "MA-MOI-DUNG")
    assert client.post("/auth/admin/register", json=body).status_code == 403          # sai mã
    r = client.post("/auth/admin/register", json={**body, "invite_code": "MA-MOI-DUNG"})
    assert r.status_code == 201 and r.json()["role"] == "admin" and r.json()["active"]
    assert client.post("/auth/login", json={"username": "sep.moi", "password": "matkhau123", "portal": "admin"}).status_code == 200
