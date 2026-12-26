"""Khách tự đặt hàng trên website: báo giá, giữ hàng (trừ tồn kho), tạo đơn, tự huỷ đơn.

Quy tắc lấy từ tài liệu chính sách (data/docs/source/giao-hang.md, thanh-toan-tra-gop.md):
- Giao tiêu chuẩn: miễn phí cho đơn từ 1.000.000đ, dưới mức đó 30.000đ. Nội thành Hà Nội / TP.HCM / Đà Nẵng 1-2 ngày,
  tỉnh thành khác 2-4 ngày làm việc.
- Giao nhanh 2-4 giờ: phụ phí 25.000đ, chỉ nội thành 3 thành phố lớn, hàng phải có sẵn ở kho của thành phố đó;
  đặt sau 16h thì giao trong ngày làm việc kế tiếp.
- COD chỉ cho đơn dưới 50.000.000đ.

Tồn kho theo kho thành phố (stock{thành phố: số}). Mỗi dòng hàng lấy trước ở kho cùng thành phố với khách, thiếu thì lấy
từ kho khác (thời gian giao như tỉnh khác). Trừ kho là thao tác tất cả hoặc không gì cả, khoá dòng sản phẩm trong DB
(app/products.py adjust_stock), nên hai khách đặt cùng lúc không mua quá số hàng còn. Huỷ đơn chưa giao thì hoàn lại kho.

Chuyển khoản / VNPay / MoMo: đơn ở trạng thái thanh toán "awaiting_payment" cho tới khi nhận được tiền (chuyển khoản: nhân
viên xác nhận; VNPay / MoMo: kết quả có chữ ký của cổng, xem app/payments/); huỷ lúc chưa trả tiền thì không tạo yêu cầu
hoàn tiền (app/actions.py _prepaid).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from app.config import get_settings
from app.data_store import get_store
from app.payments import service as payments
from app.persistence import get_persistence
from app.products import OutOfStock

log = logging.getLogger(__name__)

WAREHOUSE_CITIES = ("Hà Nội", "TP. Hồ Chí Minh", "Đà Nẵng")
OTHER_PROVINCE = "Tỉnh thành khác"
CITIES = (*WAREHOUSE_CITIES, OTHER_PROVINCE)

SHIP_FREE_FROM = 1_000_000
SHIP_FEE = 30_000
EXPRESS_FEE = 25_000
EXPRESS_CUTOFF_HOUR = 16
COD_MAX = 50_000_000
MAX_QTY_PER_LINE = 20

DELIVERY = {"standard": "Giao tiêu chuẩn", "express": "Giao nhanh 2-4 giờ"}
PAYMENT = {"COD": "Thanh toán khi nhận hàng (COD)", "bank_transfer": "Chuyển khoản ngân hàng",
           "vnpay": "VNPay (thẻ ATM, Visa/Master, QR ngân hàng)", "momo": "Ví MoMo"}
PREPAID_METHODS = ("bank_transfer", "vnpay", "momo")  # đơn chờ thanh toán ("awaiting_payment") tới khi nhận được tiền
SHOPPABLE = ("phone", "laptop", "tablet", "audio", "watch", "accessory")  # phần mềm, thẻ quà tặng: mua tại cửa hàng


class CheckoutError(Exception):
    """Lỗi do dữ liệu đặt hàng (hết hàng, sai phương thức...): thông điệp hiển thị được cho khách."""


def total_stock(p: dict) -> int:
    return sum(max(0, int(v)) for v in (p.get("stock") or {}).values())


def _lines(items: list[dict]) -> list[dict]:
    """Gộp các dòng trùng SKU, kiểm tra sản phẩm còn bán. items: [{sku, qty}]."""
    catalog = get_store().products
    merged: dict[str, int] = {}
    for it in items:
        sku = str(it["sku"]).strip().upper()
        merged[sku] = merged.get(sku, 0) + int(it["qty"])
    lines = []
    for sku, qty in merged.items():
        p = catalog.get(sku)
        if not p or not p.get("active", True):
            raise CheckoutError(f"Sản phẩm {p['name'] if p else sku} hiện không còn bán")
        if p.get("category") not in SHOPPABLE:
            raise CheckoutError(f"{p['name']} chỉ bán trực tiếp tại cửa hàng")
        if qty < 1 or qty > MAX_QTY_PER_LINE:
            raise CheckoutError(f"Mỗi sản phẩm đặt tối đa {MAX_QTY_PER_LINE} chiếc")
        lines.append({"sku": sku, "name": p["name"], "qty": qty, "unit_price": int(p["price"]), "category": p["category"],
                      "stock": dict(p.get("stock") or {})})
    if not lines:
        raise CheckoutError("Giỏ hàng trống")
    return lines


def _allocate(lines: list[dict], city: str) -> list[dict]:
    """Chọn kho cho từng dòng: kho cùng thành phố trước, sau đó kho còn nhiều hàng nhất. Raise CheckoutError nếu thiếu hàng."""
    allocations = []
    for ln in lines:
        need, stock = ln["qty"], ln["stock"]
        order = sorted(stock, key=lambda c: (c != city, -int(stock[c])))
        for c in order:
            take = min(need, max(0, int(stock[c])))
            if take:
                allocations.append({"sku": ln["sku"], "city": c, "qty": take})
                need -= take
            if not need:
                break
        if need:
            have = ln["qty"] - need
            raise CheckoutError(f"{ln['name']} chỉ còn {have} chiếc" if have else f"{ln['name']} đã hết hàng")
    return allocations


def _eta(now: datetime, city: str, delivery: str, local: bool) -> tuple[str, str]:
    """(ngày giao dự kiến ISO, mô tả cho khách)."""
    if delivery == "express":
        if now.hour < EXPRESS_CUTOFF_HOUR and now.weekday() != 6:
            return now.date().isoformat(), "Trong 2-4 giờ tới"
        nxt = now + timedelta(days=2 if now.weekday() == 5 else 1)
        return nxt.date().isoformat(), "Trong ngày làm việc kế tiếp (đặt sau 16h hoặc Chủ nhật)"
    days, text = (2, "1-2 ngày") if local else (4, "2-4 ngày làm việc")
    return (now + timedelta(days=days)).date().isoformat(), text


def quote(items: list[dict], city: str, delivery: str = "standard", payment_method: str = "COD") -> dict:
    """Báo giá (không giữ hàng): tạm tính, phí ship, tổng, ngày giao dự kiến, phương thức hợp lệ."""
    if city not in CITIES:
        raise CheckoutError("Khu vực giao hàng không hợp lệ")
    if delivery not in DELIVERY:
        raise CheckoutError("Hình thức giao hàng không hợp lệ")
    if payment_method not in PAYMENT:
        raise CheckoutError("Phương thức thanh toán không hợp lệ")
    lines = _lines(items)
    allocations = _allocate(lines, city)
    local = city in WAREHOUSE_CITIES and all(a["city"] == city for a in allocations)
    express_ok = local
    express_note = None if express_ok else (
        "Giao nhanh chỉ áp dụng nội thành Hà Nội, TP. Hồ Chí Minh, Đà Nẵng" if city not in WAREHOUSE_CITIES
        else f"Giao nhanh cần tất cả sản phẩm có sẵn tại kho {city}")
    if delivery == "express" and not express_ok:
        raise CheckoutError(express_note)
    subtotal = sum(ln["qty"] * ln["unit_price"] for ln in lines)
    shipping = (0 if subtotal >= SHIP_FREE_FROM else SHIP_FEE) + (EXPRESS_FEE if delivery == "express" else 0)
    total = subtotal + shipping
    cod_ok = total < COD_MAX
    if payment_method == "COD" and not cod_ok:
        raise CheckoutError("Đơn từ 50.000.000đ không áp dụng thanh toán khi nhận hàng, vui lòng chọn chuyển khoản")
    if payment_method in payments.PROVIDERS and (why := payments.unusable(payment_method, total)):
        raise CheckoutError(why)
    eta_date, eta_text = _eta(get_settings().now(), city, delivery, local)
    return {
        "lines": [{k: v for k, v in ln.items() if k != "stock"} | {"line_total": ln["qty"] * ln["unit_price"]} for ln in lines],
        "subtotal": subtotal, "shipping_fee": shipping, "total": total,
        "free_shipping_from": SHIP_FREE_FROM, "missing_for_free_shipping": max(0, SHIP_FREE_FROM - subtotal),
        "city": city, "delivery": delivery, "payment_method": payment_method,
        "estimated_delivery": eta_date, "eta_text": eta_text,
        "express_available": express_ok, "express_note": express_note, "cod_available": cod_ok,
        "online_available": {m: payments.unusable(m, total) is None for m in payments.PROVIDERS},
        "allocations": allocations,
    }


def bank_instructions(order: dict) -> dict:
    s = get_settings()
    return {"bank": s.bank_name, "account_no": s.bank_account_no, "account_name": s.bank_account_name,
            "amount": order["total"], "content": f"{order['order_id']} {order.get('recipient_phone') or ''}".strip()}


def _find_by_checkout(customer_id: str, checkout_id: str | None) -> dict | None:
    if not checkout_id:
        return None
    return next((o for o in get_persistence().orders.by_customer(customer_id, 20) if o.get("checkout_id") == checkout_id), None)


def place_order(customer: dict, body: dict) -> dict:
    """Tạo đơn cho khách đã đăng nhập. body: items, city, address, recipient_name, recipient_phone, delivery, payment_method,
    note, checkout_id (khoá chống tạo trùng khi bấm 2 lần / mạng gửi lại)."""
    existing = _find_by_checkout(customer["customer_id"], body.get("checkout_id"))
    if existing:
        return existing
    q = quote(body["items"], body["city"], body.get("delivery", "standard"), body.get("payment_method", "COD"))
    products = get_persistence().products
    moves = [(a["sku"], a["city"], -a["qty"]) for a in q["allocations"]]
    try:
        products.adjust_stock(moves)
    except OutOfStock as e:  # vừa có người mua mất phần hàng cuối giữa lúc báo giá và đặt
        raise CheckoutError(f"{e}. Anh/chị vui lòng cập nhật lại giỏ hàng") from None
    get_store().invalidate_products()
    s = get_settings()
    now = s.now().isoformat(timespec="seconds")
    address = body["address"].strip()
    if body["city"] not in address:
        address = f"{address}, {body['city']}" if body["city"] != OTHER_PROVINCE else address
    prepay = q["payment_method"] in PREPAID_METHODS
    events = [{"time": now, "event": "Khách đặt hàng trên website"},
              {"time": now, "event": "Đơn hàng đã được xác nhận" + (
                  ", chờ chuyển khoản" if q["payment_method"] == "bank_transfer" else
                  f", chờ thanh toán qua {payments.PROVIDERS[q['payment_method']]}" if prepay else "")}]
    order = {
        "customer_id": customer["customer_id"], "status": "confirmed", "created_at": now,
        "items": q["lines"], "subtotal": q["subtotal"], "shipping_fee": q["shipping_fee"], "total": q["total"],
        "payment_method": q["payment_method"], "payment_status": "awaiting_payment" if prepay else "cod",
        "shipping_address": address, "city": body["city"], "delivery": q["delivery"],
        "recipient_name": body["recipient_name"].strip(), "recipient_phone": body["recipient_phone"],
        "note": (body.get("note") or "").strip() or None,
        "carrier": None, "tracking_no": None, "delivered_at": None, "estimated_delivery": q["estimated_delivery"],
        "refund_status": None, "created_by": "customer:web", "channel": "web_shop", "checkout_id": body.get("checkout_id"),
        "allocations": q["allocations"], "tracking_events": events,
    }
    try:
        return get_persistence().orders.create(order)
    except Exception:
        products.adjust_stock([(sku, city, -d) for sku, city, d in moves])  # tạo đơn lỗi: trả hàng về kho
        get_store().invalidate_products()
        raise


def restock(order: dict) -> None:
    """Đơn huỷ khi chưa giao: hoàn lại kho đã giữ. Gọi trong lúc thực hiện huỷ (app/actions.py)."""
    allocs = order.get("allocations") or []
    if not allocs or order.get("restocked"):
        return
    try:
        get_persistence().products.adjust_stock([(a["sku"], a["city"], a["qty"]) for a in allocs])
        get_persistence().orders.update(order["order_id"], {"restocked": True})
        get_store().invalidate_products()
    except Exception:  # không để lỗi hoàn kho chặn việc huỷ đơn của khách
        log.exception("Không hoàn được tồn kho cho đơn %s", order.get("order_id"))
