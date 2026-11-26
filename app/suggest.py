"""AI gợi ý câu trả lời cho nhân viên đang tiếp quản hội thoại.

Đầu vào: các tin gần nhất của hội thoại + hồ sơ khách và đơn gần đây (nếu đã xác thực) + đoạn tài liệu chính sách liên quan
(RAG). Đầu ra: 2-3 bản nháp với giọng khác nhau, mỗi bản ghi rõ đoạn tài liệu nào làm căn cứ, kèm tóm tắt khách đang cần gì.

Gợi ý chỉ là bản nháp: không gửi gì cho khách, không thực hiện thao tác nào. Hoàn tiền / huỷ đơn... vẫn phải đi qua
Action Gateway (app/actions.py). Nguồn trích dẫn được lọc lại theo danh sách đã đưa cho model, nên model không bịa được nguồn.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from app import llm
from app.config import get_settings
from app.data_store import get_store

log = logging.getLogger(__name__)

MAX_MESSAGES = 12
MAX_ORDERS = 5
TOP_K = 4

SYSTEM = """Bạn là trợ lý soạn thảo cho NHÂN VIÊN chăm sóc khách hàng của {store}. Nhân viên đang trực tiếp trả lời khách;
bạn soạn sẵn bản nháp để nhân viên chọn, sửa rồi gửi. Bạn KHÔNG nói chuyện với khách.

Quy tắc:
- Viết tiếng Việt, xưng "em", gọi khách "anh/chị" (hoặc theo tên nếu biết), lịch sự, ngắn gọn (tối đa 4 câu), không dùng markdown.
- Chỉ dùng sự thật có trong HỒ SƠ KHÁCH, ĐƠN HÀNG và TÀI LIỆU bên dưới. Không bịa mã đơn, số tiền, ngày, chính sách.
  Thiếu thông tin thì bản nháp hỏi lại khách thông tin cần thiết.
- Không hứa chắc chắn hoàn tiền, huỷ đơn, đổi hàng: chỉ nói sẽ kiểm tra / tạo yêu cầu, vì các thao tác này cần duyệt.
- Mỗi bản nháp ghi "sources" là mã các đoạn TÀI LIỆU thật sự làm căn cứ (để trống nếu không dùng tài liệu).
- Trả về 2 hoặc 3 bản nháp khác nhau rõ rệt:
  1. label "Trả lời thẳng": giải quyết đúng câu hỏi mới nhất.
  2. label "Đồng cảm": mở đầu bằng xin lỗi / thấu hiểu (hợp khi khách bực hoặc gặp sự cố), rồi giải quyết.
  3. (tuỳ chọn) label "Hỏi thêm": khi cần thêm thông tin (mã đơn, ảnh lỗi...) mới xử lý được.
- "summary": một câu nêu khách đang cần gì và đang ở bước nào. "next_action": việc nhân viên nên làm tiếp (một câu, có thể rỗng).
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "next_action": {"type": "string"},
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "text": {"type": "string"},
                    "sources": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["label", "text", "sources"],
            },
        },
    },
    "required": ["summary", "next_action", "suggestions"],
}

ROLE_NAMES = {"user": "Khách", "assistant": "Bot", "staff": "Nhân viên"}


class SuggestError(Exception):
    """Không tạo được gợi ý (LLM lỗi / hết quota). Thông điệp hiển thị được cho nhân viên."""


def _transcript(messages: list[dict]) -> str:
    lines = []
    for m in messages[-MAX_MESSAGES:]:
        who = ROLE_NAMES.get(m.get("role"), m.get("role"))
        if m.get("role") == "staff" and m.get("staff_name"):
            who = f"Nhân viên {m['staff_name']}"
        lines.append(f"{who}: {(m.get('content') or '').strip()[:1200]}")
    return "\n".join(lines)


def _order_line(o: dict) -> str:
    items = ", ".join(f"{i.get('name')} x{i.get('qty')}" for i in o.get("items") or [])
    extra = []
    if o.get("carrier") or o.get("tracking_no"):
        extra.append(f"vận chuyển {o.get('carrier') or '?'} {o.get('tracking_no') or ''}".strip())
    if o.get("estimated_delivery"):
        extra.append(f"dự kiến giao {o['estimated_delivery']}")
    if o.get("delivered_at"):
        extra.append(f"đã giao {o['delivered_at']}")
    if o.get("refund_status"):
        extra.append(f"hoàn tiền: {o['refund_status']}")
    return (f"- {o['order_id']} | {o.get('status')} | đặt {str(o.get('created_at'))[:10]} | {items} | "
            f"tổng {o.get('total', 0):,}đ | {o.get('payment_method')}" + (f" | {'; '.join(extra)}" if extra else ""))


def _customer_block(customer_id: str | None) -> tuple[str, dict | None]:
    store = get_store()
    cust = store.get_customer(customer_id)
    if not cust:
        return "Chưa xác thực khách (không có hồ sơ, không xem được đơn).", None
    orders = store.orders_of(cust["customer_id"], MAX_ORDERS)
    lines = [f"Tên: {cust.get('name')} | mã {cust['customer_id']}"]
    lines += [_order_line(o) for o in orders] or ["(chưa có đơn hàng)"]
    return "\n".join(lines), {"customer_id": cust["customer_id"], "name": cust.get("name"),
                              "orders": [o["order_id"] for o in orders]}


def _query(messages: list[dict]) -> str:
    """Câu truy vấn tài liệu: các tin gần nhất của khách (tin mới nhất quan trọng nhất)."""
    texts = [m.get("content") or "" for m in messages if m.get("role") == "user"][-3:]
    return " ".join(reversed(texts))[:500]


def _retrieve(query: str) -> list[dict]:
    if not query.strip():
        return []
    try:
        from app.rag import get_retriever
        return get_retriever().search(query, top_k=TOP_K)
    except Exception:  # thiếu tài liệu không chặn được việc soạn nháp
        log.exception("Không tìm được tài liệu cho gợi ý")
        return []


def suggest(user_id: str, values: dict) -> dict:
    """values: state của hội thoại (messages, customer_id). Raise SuggestError khi không tạo được gợi ý."""
    messages = [m for m in values.get("messages") or [] if (m.get("content") or "").strip()]
    if not any(m.get("role") == "user" for m in messages):
        raise SuggestError("Khách chưa nhắn gì để gợi ý trả lời")
    s = get_settings()
    profile, customer = _customer_block(values.get("customer_id"))
    docs = _retrieve(_query(messages))
    by_id = {d["id"]: d for d in docs}
    doc_block = "\n\n".join(f"[{d['id']}] ({d['source']})\n{d['text'][:1500]}" for d in docs) or "(không có đoạn liên quan)"
    content = (f"HỒ SƠ KHÁCH VÀ ĐƠN HÀNG:\n{profile}\n\nTÀI LIỆU:\n{doc_block}\n\n"
               f"HỘI THOẠI (tin cuối là mới nhất):\n{_transcript(messages)}\n\n"
               "Soạn bản nháp cho tin trả lời tiếp theo của nhân viên.")
    try:
        out = llm.structured(role="agent", system=SYSTEM.format(store=s.store_name),
                             messages=[{"role": "user", "content": content}], schema=SCHEMA, max_tokens=2500)
    except Exception as e:
        log.exception("Gợi ý trả lời thất bại")
        raise SuggestError(f"AI chưa soạn được gợi ý ({type(e).__name__}), anh/chị thử lại sau") from e

    suggestions = []
    for sg in (out.get("suggestions") or [])[:3]:
        text = (sg.get("text") or "").strip()
        if not text:
            continue
        refs = [by_id[i] for i in dict.fromkeys(sg.get("sources") or []) if i in by_id]  # chỉ giữ nguồn có thật
        suggestions.append({"label": (sg.get("label") or "Gợi ý").strip()[:40], "text": text[:2000],
                            "sources": [{"id": r["id"], "source": r["source"], "url": r.get("url")} for r in refs]})
    if not suggestions:
        raise SuggestError("AI chưa soạn được gợi ý, anh/chị thử lại sau")
    return {
        "user_id": user_id,
        "summary": (out.get("summary") or "").strip(),
        "next_action": (out.get("next_action") or "").strip() or None,
        "suggestions": suggestions,
        "customer": customer,
        "documents": [{"id": d["id"], "source": d["source"], "url": d.get("url")} for d in docs],
        "based_on": len(messages),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
