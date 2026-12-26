"""Autonomous Case Resolution qua LangGraph (LLM giả): Supervisor chọn workflow, đề xuất -> khách xác nhận -> Action Gateway
-> phê duyệt -> báo khách. Bước kiểm duyệt LLM bị cho lỗi để câu trả lời chính là bản nháp do code soạn (kiểm tra được)."""
import pytest

from app import actions, llm
from app.data_store import get_store
from app.graph import chat, get_graph
from app.persistence import get_persistence
from tests.factories import mk_customer, mk_order

ADMIN = {"username": "admin", "name": "Quản trị viên", "role": "admin"}


def R(intents, order_id=None, phone=None, action="none", reason=None, opened=None, new_address=None, preference=None, confirmed=False):
    return {"intents": intents, "entities": {"order_id": order_id, "phone": phone, "product_query": None, "issue_description": None},
            "sentiment": "neutral", "urgency": "normal", "wants_human": False, "confidence": 0.95, "clarifying_question": None,
            "action": {"type": action, "reason": reason, "opened": opened, "new_address": new_address, "preference": preference,
                       "customer_confirmed": confirmed}}


@pytest.fixture
def fake(monkeypatch):
    state = {"router": None, "agents": []}

    def structured(*, role, **kw):
        if role == "router":
            return state["router"]
        raise RuntimeError("LLM kiểm duyệt tắt trong test")  # dùng bản nháp nguyên văn

    def run_tool_loop(*, tools, **kw):
        state["agents"].append(tools[0].name)
        return f"draft {tools[0].name}", []

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm, "run_tool_loop", run_tool_loop)
    return state


def case_of(r):
    return get_persistence().cases.get(r["case_id"])


def last_turn_steps(user):
    turns = get_persistence().analytics.turns_since(__import__("datetime").datetime(2000, 1, 1, tzinfo=__import__("datetime").timezone.utc))
    return [t for t in turns if t["user_id"] == user][-1]["steps"]


def test_refund_case_propose_confirm_approve_and_followup(fake):
    c = mk_customer()
    cid = c["customer_id"]
    o = mk_order(cid, status="delivered", payment="Momo", items=[("AU-SONY-XM5", 1)], delivered_days_ago=3)
    user = f"cus_{cid}"
    fake["router"] = R(["refund", "order_status"], order_id=o["order_id"], action="refund", reason="defective", opened=True)
    r1 = chat(user, f"Tai nghe đơn {o['order_id']} bị lỗi, mình muốn trả hàng hoàn tiền", customer_id=cid)
    assert r1["agents"] == ["case"] and fake["agents"] == []  # Supervisor không gọi Order/Refund Agent
    assert "Hoàn tiền 7.490.000đ" in r1["reply"] and "Đổi sản phẩm mới" in r1["reply"] and "xác nhận" in r1["reply"]
    case = case_of(r1)
    assert case["status"] == "awaiting_customer" and case["proposed"] == "refund" and case["analysis"]["recommended"]
    assert not [r for r in get_store().list_refund_requests() if r["order_id"] == o["order_id"]]  # chưa thực hiện gì
    plan = last_turn_steps(user)[0]
    assert plan["tool"] == "supervisor.plan" and "case_resolution" in plan["input"]["capabilities"] and "counterfactual" in plan["input"]["capabilities"]

    fake["router"] = R(["refund"], confirmed=True)  # "đồng ý": tiếp tục ca đang chờ
    r2 = chat(user, "Ok đồng ý hoàn tiền giúp mình", customer_id=cid)
    assert r2["case_id"] == case["case_id"] and "cần nhân viên duyệt" in r2["reply"] and not r2["escalated"]
    case = case_of(r2)
    assert case["status"] == "awaiting_approval" and case["chosen"] == "refund"
    rec = actions.get_action(case["actions"][0]["action_id"])
    assert rec["status"] == "pending_approval" and rec["requested_by"]["id"] == "case_resolution"

    actions.approve(rec["action_id"], ADMIN, "Đã xem video lỗi")
    assert case_of(r2)["status"] == "resolved"
    msgs = get_graph().get_state({"configurable": {"thread_id": user}}).values["messages"]
    assert msgs[-1]["kind"] == "update" and "đã được duyệt" in msgs[-1]["content"]


def test_cancel_requires_confirmation_in_later_turn(fake):
    c = mk_customer()
    cid = c["customer_id"]
    o = mk_order(cid, status="confirmed", payment="COD")
    user = f"cus_{cid}"
    # Khách nói "huỷ đơn" kèm "xác nhận" ngay lượt đầu: vẫn chỉ đề xuất, không huỷ khi chưa nghe đề xuất
    fake["router"] = R(["order_status"], order_id=o["order_id"], action="cancel_order", confirmed=True)
    r1 = chat(user, f"Huỷ đơn {o['order_id']} cho mình, xác nhận luôn", customer_id=cid)
    assert get_store().get_order(o["order_id"])["status"] == "confirmed" and "xác nhận muốn huỷ" in r1["reply"]
    fake["router"] = R(["order_status"], action="cancel_order", confirmed=True)
    r2 = chat(user, "Đúng rồi, huỷ đi", customer_id=cid)
    assert get_store().get_order(o["order_id"])["status"] == "cancelled" and "huỷ đơn" in r2["reply"]
    assert case_of(r2)["status"] == "resolved"


def test_unverified_guest_is_asked_for_phone_then_continues(fake):
    c = mk_customer()
    o = mk_order(c["customer_id"], status="delivered", payment="VNPay", items=[("AU-JBL-FLIP6", 1)], delivered_days_ago=2)
    user = f"web_case_00000{c['customer_id']}"
    fake["router"] = R(["refund"], order_id=o["order_id"], action="refund", reason="change_of_mind", opened=False)
    r1 = chat(user, f"Mình muốn trả đơn {o['order_id']} vì đổi ý")
    assert "số điện thoại" in r1["reply"] and case_of(r1)["status"] == "awaiting_customer"
    fake["router"] = R(["refund"], phone=c["phone"])
    r2 = chat(user, c["phone"])
    assert r2["customer_id"] == c["customer_id"] and "Hoàn tiền 2.590.000đ" in r2["reply"]
    state = get_graph().get_state({"configurable": {"thread_id": user}}).values
    assert state["verification"] == "phone"


def test_missing_order_lists_recent_orders(fake):
    c = mk_customer()
    o = mk_order(c["customer_id"], status="delivered", delivered_days_ago=1)
    fake["router"] = R(["refund"], action="refund")
    r = chat(f"cus_{c['customer_id']}", "Mình muốn trả hàng", customer_id=c["customer_id"])
    assert o["order_id"] in r["reply"] and "đơn nào" in r["reply"]


def test_change_address_account_verified(fake):
    c = mk_customer()
    o = mk_order(c["customer_id"], status="confirmed")
    user = f"cus_{c['customer_id']}"
    addr = "88 Trần Hưng Đạo, Phường Cầu Ông Lãnh, Quận 1, TP. Hồ Chí Minh"
    fake["router"] = R(["order_status"], order_id=o["order_id"], action="change_address", new_address=addr)
    r1 = chat(user, f"Đổi địa chỉ giao đơn {o['order_id']} sang {addr}", customer_id=c["customer_id"])
    assert addr in r1["reply"] and "xác nhận" in r1["reply"]
    fake["router"] = R(["order_status"], confirmed=True)
    r2 = chat(user, "Đúng rồi", customer_id=c["customer_id"])
    assert get_store().get_order(o["order_id"])["shipping_address"] == addr and "đã cập nhật" in r2["reply"]


def test_refund_on_undelivered_order_is_advised(fake):
    c = mk_customer()
    o = mk_order(c["customer_id"], status="shipping", eta_days=2)
    fake["router"] = R(["refund"], order_id=o["order_id"], action="refund", reason="change_of_mind")
    r = chat(f"cus_{c['customer_id']}", "Cho mình trả hàng", customer_id=c["customer_id"])
    assert "từ chối nhận hàng" in r["reply"] and case_of(r)["status"] == "closed"


def test_question_without_action_uses_qa_agents(fake):
    c = mk_customer()
    fake["router"] = R(["refund"])  # chỉ hỏi chính sách hoàn tiền, không yêu cầu thao tác
    r = chat(f"cus_{c['customer_id']}", "Chính sách hoàn tiền thế nào?", customer_id=c["customer_id"])
    assert r["agents"] == ["refund"] and r["case_id"] is None
