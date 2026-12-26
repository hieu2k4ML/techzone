"""Quét phân quyền MỌI endpoint (kiểm tra hộp đen): không token / token khách / nhân viên thường / admin.

Mỗi đường dẫn phải thuộc đúng một nhóm quyền khai báo dưới đây; route mới chưa phân nhóm làm test trượt, nên không endpoint nào
bị bỏ sót khi thêm tính năng. Tham số đường dẫn được thay bằng giá trị giả: mục tiêu là kiểm tra chặn ở tầng xác thực / phân quyền
(401 / 403) chứ không phải nghiệp vụ (404 / 422 vẫn được coi là "đã qua cửa")."""
import re
import time

import jwt
import pytest
from fastapi.testclient import TestClient

from app.auth import create_customer_token, create_token, hash_password
from app.config import get_settings
from app.main import app
from app.persistence import get_persistence

pytestmark = pytest.mark.real_auth
client = TestClient(app, raise_server_exceptions=False)

PUBLIC = [r"^/health(/live|/ready)?$", r"^/channels$", r"^/products$", r"^/chat", r"^/shop/", r"^/payments/(vnpay|momo)/", r"^/webhook/",
          r"^/auth/(login|register|admin/register)$", r"^/customer/(register|login)$", r"^/evidence-files/"]
CUSTOMER = [r"^/customer/", r"^/payments/sandbox/"]
STAFF = [r"^/admin/", r"^/auth/(me|password|change-password)$"]
# Chỉ quản trị viên (nhân viên thường nhận 403). Khoá theo (phương thức, đường dẫn mẫu).
ADMIN_ONLY = {("GET", "/admin/staff"), ("POST", "/admin/staff"), ("PATCH", "/admin/staff/{username}"),
              ("POST", "/admin/staff/{username}/approve"), ("DELETE", "/admin/staff/{username}"),
              ("POST", "/admin/products"), ("POST", "/admin/products/{sku}/images"), ("DELETE", "/admin/cache"),
              ("POST", "/admin/evals/runs"), ("DELETE", "/admin/evals/runs/{run_id}"), ("GET", "/admin/audit"),
              ("POST", "/admin/payments/reconciliations"), ("POST", "/admin/payments/check-pending")}
HIDDEN = [("GET", "/payments/vnpay/return"), ("GET", "/payments/momo/return"), ("GET", "/evidence-files/{evidence_id}/{name}")]


def routes() -> list[tuple[str, str]]:
    out = [(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops if m.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE")]
    return sorted(set(out + HIDDEN))


def concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "X0001", path)


def group(path: str) -> str:
    for name, pats in (("public", PUBLIC), ("customer", CUSTOMER), ("staff", STAFF)):
        if any(re.search(p, path) for p in pats):
            return name
    return "unclassified"


def call(method: str, path: str, token: str | None = None):
    h = {"Authorization": f"Bearer {token}"} if token else {}
    return client.request(method, concrete(path), headers=h, json={} if method in ("POST", "PUT", "PATCH") else None)


@pytest.fixture(scope="module")
def tokens():
    p = get_persistence()
    sfx = str(int(time.time() * 1000))[-7:]
    agent = p.staff.create(f"agentsec{sfx}", "Sec Test", "agent", hash_password("matkhau-dai-123"))
    admin = p.staff.create(f"adminsec{sfx}", "Sec Admin", "admin", hash_password("matkhau-dai-123"))
    cust = p.customers.create("Khach Sec", f"07{sfx}{sfx[:1]}"[:10], None, hash_password("matkhau123"))
    return {"agent": create_token(agent)[0], "admin": create_token(admin)[0], "customer": create_customer_token(cust)[0]}


def test_every_route_is_classified():
    missing = [(m, p) for m, p in routes() if group(p) == "unclassified"]
    assert not missing, f"Route chưa khai báo nhóm quyền: {missing}"


def test_staff_routes_reject_anonymous_and_customers(tokens):
    bad = []
    for m, p in routes():
        if group(p) != "staff":
            continue
        for who, tok in (("anon", None), ("customer", tokens["customer"])):
            r = call(m, p, tok)
            if r.status_code not in (401, 403):
                bad.append((who, m, p, r.status_code))
    assert not bad, bad


def test_customer_routes_reject_anonymous_and_staff_tokens(tokens):
    bad = []
    for m, p in routes():
        if group(p) != "customer" or re.search(r"/customer/(register|login)$", p):
            continue
        for who, tok in (("anon", None), ("staff", tokens["agent"])):
            r = call(m, p, tok)
            if r.status_code not in (401, 403):
                bad.append((who, m, p, r.status_code))
    assert not bad, bad


def test_admin_only_routes_forbid_regular_staff(tokens):
    known = set(routes())
    for key in ADMIN_ONLY:
        assert key in known, f"ADMIN_ONLY có route không tồn tại: {key}"
    bad = []
    for m, p in routes():
        if group(p) != "staff":
            continue
        r = call(m, p, tokens["agent"])
        if (m, p) in ADMIN_ONLY and r.status_code != 403:
            bad.append(("agent được vào route chỉ dành cho admin", m, p, r.status_code))
        if (m, p) not in ADMIN_ONLY and r.status_code in (401, 403):
            bad.append(("agent bị chặn sai", m, p, r.status_code))
        if (m, p) in ADMIN_ONLY and call(m, p, tokens["admin"]).status_code in (401, 403):
            bad.append(("admin bị chặn", m, p))
    assert not bad, bad


def test_token_tampering_rejected(tokens):
    s = get_settings()
    claims = jwt.decode(tokens["agent"], options={"verify_signature": False})
    forged = {
        "wrong_key": jwt.encode(claims, "khoa-sai-" + "x" * 40, algorithm="HS256"),
        "alg_none": jwt.encode({**claims, "role": "admin"}, key=None, algorithm="none"),
        "expired": jwt.encode({**claims, "exp": int(time.time()) - 10}, s.jwt_secret, algorithm="HS256"),
        "escalate_role": jwt.encode({**claims, "role": "admin"}, "khoa-sai-" + "y" * 40, algorithm="HS256"),
        "garbage": "abc.def.ghi",
    }
    for name, tok in forged.items():
        assert call("GET", "/admin/stats", tok).status_code == 401, name
    # token khách sửa typ thành staff (không có khoá ký) bị từ chối
    c = jwt.decode(tokens["customer"], options={"verify_signature": False})
    assert call("GET", "/admin/stats", jwt.encode({**c, "typ": "staff"}, "khoa-sai-" + "z" * 40, algorithm="HS256")).status_code == 401


def test_disabled_staff_token_stops_working(tokens):
    p = get_persistence()
    claims = jwt.decode(tokens["agent"], options={"verify_signature": False})
    assert call("GET", "/admin/stats", tokens["agent"]).status_code == 200
    p.staff.update(claims["sub"], {"active": False})
    try:
        assert call("GET", "/admin/stats", tokens["agent"]).status_code == 401
    finally:
        p.staff.update(claims["sub"], {"active": True})
