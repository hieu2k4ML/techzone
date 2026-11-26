"""Action Gateway: quyền hạn, điều kiện, phê duyệt (kể cả kiểm tra lại khi duyệt, không tự duyệt), nhật ký, chuỗi hoàn tiền."""
import pytest
from fastapi.testclient import TestClient

from app import actions
from app.actions import Actor, Conflict, PermissionDenied
from app.auth import current_staff
from app.data_store import get_store
from app.main import app
from app.persistence import get_persistence
from tests.factories import mk_customer, mk_order

client = TestClient(app)
AGENT_LAN = {"username": "lan.nv", "name": "Lan", "role": "agent"}
AGENT_MAI = {"username": "mai.tt", "name": "Mai", "role": "agent"}
ADMIN = {"username": "admin", "name": "Quản trị viên", "role": "admin"}


def bot(cid, verification="account"):
    return Actor.bot("case_resolution", cid, verification)


def failed_checks(rec):
    return {c["name"] for c in rec["checks"] if not c["ok"] and c.get("blocking", True)}


def test_bot_cannot_send_notifications():
    c = mk_customer()
    rec = actions.request("notification.send", {"customer_id": c["customer_id"], "message": "Xin chào, đơn của anh/chị đã giao"}, bot(c["customer_id"]))
    assert rec["status"] == "denied" and [h["event"] for h in rec["history"]] == ["requested", "denied"]


def test_bot_cancel_unshipped_order_auto_and_chain_refund():
    c = mk_customer()
    o = mk_order(c["customer_id"], status="confirmed", payment="VNPay", items=[("AU-JBL-FLIP6", 1)])  # 2.590.000đ
    rec = actions.request("order.cancel", {"order_id": o["order_id"], "customer_confirmed": True}, bot(c["customer_id"]))
    assert rec["status"] == "executed" and rec["approval"]["mode"] == "auto"
    assert get_store().get_order(o["order_id"])["status"] == "cancelled"
    refund = rec["result"]["refund"]
    assert refund["status"] == "executed" and refund["amount"] == 2_590_000  # ≤ 5 triệu: hoàn tự động
    assert get_store().get_refund_request(refund["refund_request_id"])["status"] == "approved_pending_return"
    events = [h["event"] for h in rec["history"]]
    assert events == ["requested", "checked", "auto_approved", "executed"]


def test_cancel_conditions_block():
    c, other = mk_customer(), mk_customer()
    shipping = mk_order(c["customer_id"], status="shipping", eta_days=2)
    rec = actions.request("order.cancel", {"order_id": shipping["order_id"], "customer_confirmed": True}, bot(c["customer_id"]))
    assert rec["status"] == "blocked" and failed_checks(rec) == {"cancellable_status"}
    mine = mk_order(c["customer_id"])
    assert failed_checks(actions.request("order.cancel", {"order_id": mine["order_id"], "customer_confirmed": True}, bot(other["customer_id"]))) == {"ownership"}
    assert failed_checks(actions.request("order.cancel", {"order_id": mine["order_id"], "customer_confirmed": False}, bot(c["customer_id"]))) == {"customer_confirmed"}
    assert failed_checks(actions.request("order.cancel", {"order_id": "DH00000"}, bot(c["customer_id"]))) == {"order_exists"}
    assert get_store().get_order(mine["order_id"])["status"] == "confirmed"


def test_large_refund_needs_admin_and_no_self_approval():
    c = mk_customer()
    o = mk_order(c["customer_id"], status="confirmed", payment="Thẻ tín dụng", items=[("LT-LN-LOQ", 1)])  # 26.490.000đ
    rec = actions.request("order.cancel", {"order_id": o["order_id"], "customer_confirmed": True}, bot(c["customer_id"]))
    child = actions.get_action(rec["result"]["refund"]["action_id"])
    assert child["status"] == "pending_approval" and child["approval"]["role"] == "admin"
    refund = get_store().get_refund_request(child["links"]["refund_request_id"])
    assert refund["status"] == "pending_human_review" and refund["action_id"] == child["action_id"]
    with pytest.raises(PermissionDenied, match="quản trị viên"):
        actions.approve(child["action_id"], AGENT_LAN)
    done = actions.approve(child["action_id"], ADMIN, "Đã kiểm tra")
    assert done["status"] == "executed" and done["decided_by"] == "admin"
    assert get_store().get_refund_request(refund["request_id"])["status"] == "approved_pending_return"
    with pytest.raises(Conflict):
        actions.approve(child["action_id"], ADMIN)


def test_staff_request_needs_another_staff():
    c = mk_customer()
    o = mk_order(c["customer_id"], status="delivered", payment="Momo", items=[("AU-SONY-XM5", 1)], delivered_days_ago=3)  # 7.490.000đ
    rec = actions.request("refund.create", {"order_id": o["order_id"], "reason": "defective", "opened": True}, Actor.staff(AGENT_LAN))
    assert rec["status"] == "pending_approval" and rec["approval"]["role"] == "agent"
    with pytest.raises(PermissionDenied, match="tự duyệt"):
        actions.approve(rec["action_id"], AGENT_LAN)
    assert actions.approve(rec["action_id"], AGENT_MAI)["status"] == "executed"


def test_reject_marks_linked_refund_rejected():
    c = mk_customer()
    o = mk_order(c["customer_id"], status="delivered", payment="Momo", items=[("AU-SONY-XM5", 1)], delivered_days_ago=2)
    rec = actions.request("refund.create", {"order_id": o["order_id"], "reason": "defective", "opened": True, "customer_confirmed": True},
                          bot(c["customer_id"]))
    actions.reject(rec["action_id"], AGENT_LAN, "Thiếu ảnh lỗi")
    r = get_store().get_refund_request(rec["links"]["refund_request_id"])
    assert r["status"] == "rejected" and r["staff_note"] == "Thiếu ảnh lỗi"


def test_change_address_by_verification_and_recheck_on_approval():
    c = mk_customer()
    o = mk_order(c["customer_id"], status="confirmed")
    addr = "45 Nguyễn Huệ, Phường Bến Nghé, Quận 1, TP. Hồ Chí Minh"
    ok = actions.request("order.change_address", {"order_id": o["order_id"], "new_address": addr, "customer_confirmed": True},
                         bot(c["customer_id"], "account"))
    assert ok["status"] == "executed" and get_store().get_order(o["order_id"])["shipping_address"] == addr
    assert failed_checks(actions.request("order.change_address", {"order_id": o["order_id"], "new_address": "abc", "customer_confirmed": True},
                                         bot(c["customer_id"]))) == {"address_valid"}
    # Chỉ xác thực bằng SĐT trong chat: cần nhân viên duyệt; trong lúc chờ, đơn đã giao cho vận chuyển -> duyệt bị chặn
    o2 = mk_order(c["customer_id"], status="confirmed")
    pending = actions.request("order.change_address", {"order_id": o2["order_id"], "new_address": addr, "customer_confirmed": True},
                              bot(c["customer_id"], "phone"))
    assert pending["status"] == "pending_approval" and pending["risk"] == "medium"
    get_persistence().orders.update(o2["order_id"], {"status": "shipping"})
    after = actions.approve(pending["action_id"], AGENT_LAN)
    assert after["status"] == "blocked" and "thay đổi" in after["note"]
    assert get_store().get_order(o2["order_id"])["shipping_address"] != addr


def test_idempotency_key_returns_same_request():
    c = mk_customer()
    o = mk_order(c["customer_id"], status="confirmed", payment="COD")
    a = actions.request("order.cancel", {"order_id": o["order_id"], "customer_confirmed": True}, bot(c["customer_id"]), idempotency_key=f"k:{o['order_id']}")
    b = actions.request("order.cancel", {"order_id": o["order_id"], "customer_confirmed": True}, bot(c["customer_id"]), idempotency_key=f"k:{o['order_id']}")
    assert a["action_id"] == b["action_id"] and a["result"]["refund"] is None  # COD: không cần hoàn tiền


def test_notification_checks_and_limits():
    c = mk_customer()
    own = mk_order(c["customer_id"])
    staff = Actor.staff(AGENT_LAN)
    foreign = actions.request("notification.send", {"customer_id": c["customer_id"], "message": "Đơn DH10002 của anh/chị đang được xử lý ạ"}, staff)
    assert foreign["status"] == "blocked" and failed_checks(foreign) == {"no_foreign_data"}
    for i in range(3):
        sent = actions.request("notification.send", {"customer_id": c["customer_id"], "message": f"Đơn {own['order_id']} cập nhật lần {i}"}, staff)
        assert sent["status"] == "executed" and sent["result"]["user_id"] == f"cus_{c['customer_id']}"
    fourth = actions.request("notification.send", {"customer_id": c["customer_id"], "message": f"Đơn {own['order_id']} cập nhật lần 4"}, staff)
    assert fourth["status"] == "blocked" and failed_checks(fourth) == {"rate_limit"}
    # Tin đã gửi nằm trong hội thoại tài khoản của khách, đánh dấu là thông báo
    msgs = client.get(f"/admin/conversations/cus_{c['customer_id']}").json()["messages"]
    assert len(msgs) == 3 and all(m["kind"] == "notification" for m in msgs)
    # Hệ thống chỉ được đề xuất: chờ nhân viên duyệt
    c2 = mk_customer()
    prop = actions.request("notification.send", {"customer_id": c2["customer_id"], "message": "TechZone xin thông báo đơn hàng sắp giao"},
                           Actor.system("proactive"))
    assert prop["status"] == "pending_approval"


def test_approval_api_and_order_patch(monkeypatch):
    c = mk_customer()
    o = mk_order(c["customer_id"], status="shipping", payment="Momo", eta_days=1, items=[("AU-JBL-FLIP6", 1)])
    # Nhân viên (không phải admin) huỷ đơn đang giao: 202, chờ quản trị viên
    admin_override = app.dependency_overrides[current_staff]
    app.dependency_overrides[current_staff] = lambda: {**AGENT_LAN, "active": True}
    try:
        r = client.patch(f"/admin/orders/{o['order_id']}", json={"status": "cancelled"})
        assert r.status_code == 202 and r.json()["status"] == "shipping"
        aid = r.json()["pending_action"]["action_id"]
        assert client.post(f"/admin/actions/{aid}/approve", json={}).status_code == 403
    finally:
        app.dependency_overrides[current_staff] = admin_override
    # (fixture mặc định: admin) duyệt qua API -> đơn huỷ, chuỗi hoàn tiền tự động vì ≤ 5 triệu
    assert any(a["action_id"] == aid for a in client.get("/admin/actions?status=pending_approval").json())
    done = client.post(f"/admin/actions/{aid}/approve", json={"note": "Khách gọi điện xác nhận"}).json()
    assert done["status"] == "executed" and get_store().get_order(o["order_id"])["status"] == "cancelled"
    assert done["result"]["refund"]["status"] == "executed"
    perms = client.get("/admin/permissions").json()
    assert {a["action"] for a in perms["actions"]} >= {"refund.create", "order.cancel", "order.change_address", "notification.send"}
    assert client.get("/admin/stats").json()["pending_approvals"] >= 0
