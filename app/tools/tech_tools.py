from __future__ import annotations

from app.data_store import get_store
from app.tools.base import Tool, ToolContext, nullable


def search_kb(ctx: ToolContext, query: str, product_category: str | None) -> dict:
    """Tìm hướng dẫn xử lý lỗi (bài KB của cửa hàng + tài liệu hãng cào về) qua retriever dùng chung với RAG Agent."""
    from app.rag import get_retriever  # import muộn để tránh vòng import

    hits = get_retriever().search(query, top_k=3, doc_type="troubleshooting", product=product_category)
    return {"articles": [{"id": h["id"], "source": h["source"], "content": h["text"], "url": h["url"],
                          "relevance": h["rerank_score"]} for h in hits],
            "note": "Bài có url là tài liệu của hãng: nêu tên hãng khi dẫn hướng dẫn."}


def get_known_issues(ctx: ToolContext, sku: str | None) -> dict:
    issues = get_store().known_issues
    if sku:
        issues = [i for i in issues if i["sku"] == sku.upper()]
    return {"known_issues": issues}


def create_support_ticket(ctx: ToolContext, summary: str, product_sku: str | None, order_id: str | None, priority: str) -> dict:
    t = get_store().add_ticket({
        "type": "tech_support", "customer_id": ctx.customer_id, "channel_user_id": ctx.channel_user_id,
        "summary": summary, "product_sku": product_sku, "order_id": order_id, "priority": priority,
        "created_at": ctx.now.isoformat(), "status": "open",
    })
    return {"ticket_id": t["ticket_id"], "message": "Đã tạo phiếu hỗ trợ, kỹ thuật viên sẽ liên hệ trong 24 giờ làm việc."}


TECH_TOOLS = [
    Tool("search_kb", "Tìm bài hướng dẫn xử lý lỗi trong cơ sở tri thức.",
         {"query": {"type": "string", "description": "Mô tả lỗi, ví dụ 'không sạc được', 'laptop không lên nguồn'"},
          "product_category": nullable("string", "phone/laptop/tablet/audio/watch/software", enum=["phone", "laptop", "tablet", "audio", "watch", "software", None])},
         search_kb),
    Tool("get_known_issues", "Danh sách lỗi đã biết theo SKU (null = tất cả).", {"sku": nullable("string", "Mã SKU")}, get_known_issues),
    Tool("create_support_ticket", "Tạo phiếu cho kỹ thuật viên khi hướng dẫn không giải quyết được hoặc lỗi phần cứng.",
         {"summary": {"type": "string", "description": "Tóm tắt lỗi và các bước khách đã thử"},
          "product_sku": nullable("string", "SKU nếu biết"), "order_id": nullable("string", "Mã đơn nếu biết"),
          "priority": {"type": "string", "enum": ["low", "normal", "high"]}},
         create_support_ticket),
]
