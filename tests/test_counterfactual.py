"""Counterfactual: liệt kê và chấm điểm mọi phương án theo chính sách, không bao giờ đề xuất phương án trái chính sách."""
from app.workflows.counterfactual import simulate
from tests.factories import mk_customer, mk_order


def keys(sim, feasible=True):
    return [o["key"] for o in sim["options"] if o["feasible"] == feasible]


def opt(sim, key):
    return next(o for o in sim["options"] if o["key"] == key)


def test_defective_within_30_days():
    c = mk_customer()
    o = mk_order(c["customer_id"], status="delivered", payment="Momo", items=[("AU-SONY-XM5", 1)], delivered_days_ago=5)
    sim = simulate(o, situation="defective", opened=True)
    assert set(keys(sim)) >= {"refund", "exchange", "warranty_repair"}
    refund = opt(sim, "refund")
    assert refund["refund_amount"] == 7_490_000 and refund["approval"] == "agent" and refund["policy"] == "needs_review"
    assert sim["recommended"] == "exchange"  # nhanh, tự duyệt -> điểm cao nhất khi khách không nêu mong muốn
    assert simulate(o, situation="defective", opened=True, preference="refund")["options"][0]["score"] >= refund["score"]


def test_defective_after_30_days_only_warranty():
    c = mk_customer()
    o = mk_order(c["customer_id"], status="delivered", items=[("LT-AS-VIVO15", 1)], delivered_days_ago=60)
    sim = simulate(o, situation="defective")
    assert "refund" in keys(sim, False) and "exchange" in keys(sim, False)
    assert sim["recommended"] == "warranty_repair"
    assert "troubleshoot" in keys(sim)  # ASUS Vivobook có lỗi đã biết của hãng
    assert sim["options"][-1]["feasible"] is False  # phương án trái chính sách xếp cuối, chỉ để giải thích


def test_change_of_mind_opened_loses_restocking_fee():
    c = mk_customer()
    o = mk_order(c["customer_id"], status="delivered", items=[("AC-ANK-65W", 1)], delivered_days_ago=2)
    refund = opt(simulate(o, situation="change_of_mind", opened=True), "refund")
    assert refund["refund_amount"] == round(790_000 * 0.85) and refund["customer_loss"] == 790_000 - round(790_000 * 0.85)


def test_shipping_and_unshipped_orders():
    c = mk_customer()
    shipping = mk_order(c["customer_id"], status="shipping", payment="VNPay", eta_days=1)
    assert set(keys(simulate(shipping, situation="cancel_order"))) == {"refuse_delivery", "receive_then_return", "keep"}
    pending = mk_order(c["customer_id"], status="confirmed", payment="Thẻ tín dụng", items=[("LT-LN-LOQ", 1)])
    sim = simulate(pending, situation="cancel_order")
    assert sim["recommended"] == "cancel" and opt(sim, "cancel")["approval"] == "admin"  # hoàn 26,49 triệu > ngưỡng quản trị
