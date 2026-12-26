"""Cửa hàng công khai: danh mục sản phẩm cho khách xem và báo giá giỏ hàng (không cần đăng nhập).
Đặt hàng / huỷ đơn cần đăng nhập tài khoản khách: xem app/api/customer_routes.py."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app import checkout
from app.payments import service as payments
from app.data_store import get_store
from app.schemas import QuoteIn

router = APIRouter(prefix="/shop", tags=["cửa hàng"])


def _public(p: dict) -> dict:
    stock = {c: max(0, int(v)) for c, v in (p.get("stock") or {}).items()}
    return {"sku": p["sku"], "name": p["name"], "category": p["category"], "brand": p.get("brand") or "", "price": p["price"],
            "specs": p.get("specs") or {}, "warranty_months": p.get("warranty_months"), "description": p.get("description") or "",
            "stock": stock, "in_stock": sum(stock.values()), "orderable": p["category"] in checkout.SHOPPABLE,
            "images": list(p.get("images") or []),
            # ghi công tác giả cho ảnh giấy phép mở (CC BY / CC BY-SA bắt buộc ghi tên tác giả và giấy phép)
            "image_credits": {u: c for u, c in (p.get("image_credits") or {}).items() if u in (p.get("images") or [])}}


@router.get("/products")
def shop_products():
    return [_public(p) for p in get_store().active_products()]


@router.get("/products/{sku}")
def shop_product(sku: str):
    p = get_store().products.get(sku.strip().upper())
    if not p or not p.get("active", True):
        raise HTTPException(404, "Không tìm thấy sản phẩm")
    return _public(p)


@router.get("/options")
def shop_options():
    """Khu vực giao, hình thức giao, phương thức thanh toán và các mốc phí (để giao diện hiển thị đúng chính sách)."""
    return {"cities": list(checkout.CITIES), "warehouse_cities": list(checkout.WAREHOUSE_CITIES),
            "delivery": checkout.DELIVERY, "payment": checkout.PAYMENT,
            "free_shipping_from": checkout.SHIP_FREE_FROM, "shipping_fee": checkout.SHIP_FEE,
            "express_fee": checkout.EXPRESS_FEE, "cod_max": checkout.COD_MAX,
            "online": payments.methods()}


@router.post("/quote")
def shop_quote(body: QuoteIn):
    try:
        q = checkout.quote([i.model_dump() for i in body.items], body.city, body.delivery, body.payment_method)
    except checkout.CheckoutError as e:
        raise HTTPException(409, str(e)) from None
    q.pop("allocations")  # kho nào xuất hàng là chuyện nội bộ
    return q
