from __future__ import annotations

from app.data_store import get_store
from app.tools.base import Tool, ToolContext, ToolError, nullable, strip_accents

CATEGORIES = ["phone", "laptop", "tablet", "audio", "watch", "accessory", "software", "gift_card"]


def _haystack(p: dict) -> str:
    return strip_accents(" ".join([p["name"], p["brand"], p["category"], p["description"], " ".join(f"{k} {v}" for k, v in p["specs"].items())]))


def _public(p: dict) -> dict:
    return {"sku": p["sku"], "name": p["name"], "brand": p["brand"], "category": p["category"], "price": p["price"],
            "warranty_months": p["warranty_months"], "specs": p["specs"], "in_stock": p.get("active", True) and sum(p["stock"].values()) > 0}


def search_products(ctx: ToolContext, query: str, category: str | None, max_price: int | None) -> dict:
    terms = [t for t in strip_accents(query).split() if len(t) > 1]
    results = []
    for p in get_store().active_products():
        if category and p["category"] != category:
            continue
        if max_price and p["price"] > max_price:
            continue
        hay = _haystack(p)
        score = sum(1 for t in terms if t in hay) if terms else 1
        if score:
            results.append((score, p))
    results.sort(key=lambda x: (-x[0], x[1]["price"]))
    return {"count": len(results), "products": [_public(p) for _, p in results[:6]]}


def get_product(ctx: ToolContext, sku: str) -> dict:
    p = get_store().products.get(sku.strip().upper())
    if not p:
        raise ToolError(f"Không có sản phẩm mã {sku}. Dùng search_products để tìm đúng mã.")
    out = {**_public(p), "description": p["description"]}
    if not p.get("active", True):
        out["discontinued"] = True  # ngừng kinh doanh: không còn bán, vẫn tra cứu được cho đơn cũ
    return out


def check_inventory(ctx: ToolContext, sku: str) -> dict:
    p = get_store().products.get(sku.strip().upper())
    if not p:
        raise ToolError(f"Không có sản phẩm mã {sku}.")
    return {"sku": p["sku"], "name": p["name"], "stock_by_city": p["stock"], "online_available": p.get("active", True) and sum(p["stock"].values()) > 0}


def compare_products(ctx: ToolContext, skus: list[str]) -> dict:
    store = get_store()
    found = [store.products[s.upper()] for s in skus if s.upper() in store.products]
    if len(found) < 2:
        raise ToolError("Cần ít nhất 2 mã sản phẩm hợp lệ để so sánh.")
    return {"products": [_public(p) for p in found]}


PRODUCT_TOOLS = [
    Tool("search_products", "Tìm sản phẩm theo từ khoá (tên, hãng, thông số). Trả về giá và tồn kho hiện tại.",
         {"query": {"type": "string", "description": "Từ khoá, ví dụ 'laptop gaming', 'iphone 16', 'tai nghe chống ồn'"},
          "category": nullable("string", "Lọc theo danh mục", enum=CATEGORIES + [None]),
          "max_price": nullable("integer", "Giá tối đa (VND)")}, search_products),
    Tool("get_product", "Lấy thông tin chi tiết một sản phẩm theo mã SKU.",
         {"sku": {"type": "string"}}, get_product),
    Tool("check_inventory", "Kiểm tra tồn kho theo từng thành phố của một SKU.",
         {"sku": {"type": "string"}}, check_inventory),
    Tool("compare_products", "So sánh thông số và giá của 2-4 sản phẩm.",
         {"skus": {"type": "array", "items": {"type": "string"}, "description": "Danh sách 2-4 SKU"}}, compare_products),
]
