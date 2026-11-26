import json
from datetime import datetime, timedelta

import pytest

from app.persistence import get_persistence
from app.data_store import get_store
from app.policies.refund import check_eligibility
from app.tools import ToolContext, ToolError
from app.tools.order_tools import get_order, list_my_orders
from app.tools.product_tools import search_products
from app.tools.refund_tools import check_refund_eligibility, create_refund_request
from app.tools.tech_tools import search_kb

NOW = datetime(2026, 11, 24, 9, 0)


def order(status="delivered", days_ago=3, items=None, total=None, refund_status=None):
    items = items or [{"sku": "AU-SONY-XM5", "name": "Sony", "qty": 1, "unit_price": 7_490_000, "category": "audio"}]
    sub = sum(i["qty"] * i["unit_price"] for i in items)
    return {"status": status, "items": items, "total": total or sub, "shipping_fee": 0, "refund_status": refund_status,
            "delivered_at": (NOW - timedelta(days=days_ago)).isoformat() if status == "delivered" else None}


CHEAP = [{"sku": "AC-ANK-65W", "name": "Sạc", "qty": 1, "unit_price": 790_000, "category": "accessory"}]


# ---------------- chính sách hoàn tiền
def test_defective_within_30_days_large_amount_needs_review():
    r = check_eligibility(order(days_ago=20), "defective", NOW)
    assert r.decision == "needs_review" and r.refund_amount == 7_490_000 and r.requires_human_approval


def test_defective_cheap_is_eligible():
    r = check_eligibility(order(days_ago=20, items=CHEAP), "defective", NOW)
    assert r.decision == "eligible" and r.refund_amount == 790_000


def test_defective_after_30_days_not_eligible():
    assert check_eligibility(order(days_ago=31), "defective", NOW).decision == "not_eligible"


def test_change_of_mind_opened_restocking_fee():
    r = check_eligibility(order(days_ago=2, items=CHEAP), "change_of_mind", NOW, opened=True)
    assert r.decision == "eligible" and r.refund_amount == round(790_000 * 0.85)


def test_change_of_mind_after_7_days():
    assert check_eligibility(order(days_ago=8, items=CHEAP), "change_of_mind", NOW).decision == "not_eligible"


def test_hygiene_and_digital_items():
    airpods = [{"sku": "AU-APP-PRO2", "name": "AirPods", "qty": 1, "unit_price": 5_990_000, "category": "audio"}]
    assert check_eligibility(order(items=airpods), "change_of_mind", NOW, opened=True).decision == "not_eligible"
    sw = [{"sku": "SW-MS365-1Y", "name": "M365", "qty": 1, "unit_price": 1_190_000, "category": "software"}]
    assert check_eligibility(order(items=sw), "change_of_mind", NOW).decision == "not_eligible"


def test_status_rules():
    assert check_eligibility(order(status="pending", items=CHEAP), "change_of_mind", NOW).decision == "eligible"
    assert check_eligibility(order(status="shipping"), "change_of_mind", NOW).decision == "not_eligible"
    assert check_eligibility(order(refund_status="refunded"), "defective", NOW).decision == "not_eligible"
    assert check_eligibility(order(days_ago=2), "damaged_in_shipping", NOW).decision == "needs_review"


# ---------------- quyền truy cập đơn hàng
def test_order_requires_verification_and_ownership():
    store = get_store()
    o = store.get_order("DH20001")
    owner = store.get_customer(o["customer_id"])

    with pytest.raises(ToolError, match="NEED_VERIFICATION"):
        get_order(ToolContext(), "DH20001", None)
    with pytest.raises(ToolError, match="không khớp"):
        get_order(ToolContext(), "DH20001", "0900000000")

    ctx = ToolContext()
    res = get_order(ctx, "dh20001", "+84" + owner["phone"][1:])  # chuẩn hoá +84 và chữ thường
    assert res["order_id"] == "DH20001" and ctx.customer_id == owner["customer_id"]
    assert "Lý Thường Kiệt" not in res["shipping_address"]  # địa chỉ bị che

    other = next(c for c in get_persistence().customers.list() if c["customer_id"] != owner["customer_id"])
    with pytest.raises(ToolError, match="không thuộc"):
        get_order(ToolContext(customer_id=other["customer_id"]), "DH20001", None)


def test_list_orders_for_linked_customer():
    res = list_my_orders(ToolContext(customer_id="C001"), None)
    ids = [o["order_id"] for o in res["orders"]]
    assert "DH20001" in ids and "DH20002" in ids


def test_refund_tools_end_to_end():
    # Đơn riêng của test (DH20001 dùng chung với test khác đã có yêu cầu hoàn tiền -> Action Gateway chặn trùng)
    from app.persistence import get_persistence
    p = get_persistence()
    if not p.orders.get("DH29001"):
        p.orders.create({**p.orders.get("DH20001"), "order_id": "DH29001"})
    ctx = ToolContext(customer_id="C001", now=NOW)
    res = check_refund_eligibility(ctx, "DH29001", None, "change_of_mind", True, None)
    assert res["decision"] == "not_eligible"  # AirPods đã mở hộp
    res = check_refund_eligibility(ctx, "DH29001", None, "defective", True, None)
    assert res["decision"] == "needs_review"  # 5.990.000đ > ngưỡng 5 triệu
    with pytest.raises(ToolError):
        create_refund_request(ctx, "DH29001", None, "defective", True, None, False)
    req = create_refund_request(ctx, "DH29001", None, "defective", True, None, True)
    assert req["status"] == "pending_human_review" and req["action_id"].startswith("AR")
    # Gọi lại cùng yêu cầu (model lặp tool): idempotent, không tạo yêu cầu thứ hai
    assert create_refund_request(ctx, "DH29001", None, "defective", True, None, True)["request_id"] == req["request_id"]
    # Yêu cầu khác lý do cho cùng đơn khi yêu cầu trước còn xử lý: bị chặn trùng
    with pytest.raises(ToolError, match="đang xử lý"):
        create_refund_request(ctx, "DH29001", None, "wrong_item", True, None, True)


def test_search():
    res = search_products(ToolContext(), "tai nghe chống ồn sony", None, None)
    assert res["products"][0]["sku"] == "AU-SONY-XM5"
    res = search_products(ToolContext(), "laptop", "laptop", 20_000_000)
    assert all(p["price"] <= 20_000_000 and p["category"] == "laptop" for p in res["products"])
    kb = search_kb(ToolContext(), "điện thoại không sạc được", "phone")
    assert kb["articles"][0]["id"] == "KB001"


def test_tool_specs_are_strict_valid():
    from app.tools import ORDER_TOOLS, PRODUCT_TOOLS, REFUND_TOOLS, TECH_TOOLS
    for t in ORDER_TOOLS + PRODUCT_TOOLS + REFUND_TOOLS + TECH_TOOLS:
        spec = t.spec()
        json.dumps(spec)
        assert set(spec["input_schema"]["required"]) == set(spec["input_schema"]["properties"])
