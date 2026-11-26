"""Danh mục capability mà Supervisor có thể gọi: agent hỏi-đáp, workflow tự động và workflow vận hành.

Supervisor hội thoại (app/supervisor.py) chọn capability cho từng lượt chat; Supervisor vận hành (app/workflows/ops.py) chọn
workflow chạy nền. Danh mục này là nguồn mô tả chung: hiển thị trong dashboard và để kiểm tra mỗi quyết định có căn cứ.
"""
from __future__ import annotations

CAPABILITIES: list[dict] = [
    # ---- agent hỏi - đáp (LLM + tool chỉ đọc, riêng Refund Agent tạo yêu cầu hoàn tiền qua Action Gateway)
    {"key": "agent.order", "name": "Order Agent", "kind": "agent", "scope": "conversation", "uses_llm": True, "actions": [],
     "description": "Tra cứu đơn hàng, hành trình vận chuyển.", "trigger": "Intent order_status / complaint (không có yêu cầu thao tác)"},
    {"key": "agent.product", "name": "Product Agent", "kind": "agent", "scope": "conversation", "uses_llm": True, "actions": [],
     "description": "Tư vấn sản phẩm, giá, tồn kho, so sánh.", "trigger": "Intent product_info"},
    {"key": "agent.tech", "name": "Technical Agent", "kind": "agent", "scope": "conversation", "uses_llm": True, "actions": [],
     "description": "Hướng dẫn xử lý lỗi, lỗi đã biết, tạo phiếu kỹ thuật.", "trigger": "Intent tech_support"},
    {"key": "agent.refund", "name": "Refund Agent", "kind": "agent", "scope": "conversation", "uses_llm": True, "actions": ["refund.create"],
     "description": "Giải thích điều kiện hoàn tiền (chính sách tính bằng code).", "trigger": "Intent refund khi khách chỉ hỏi, chưa yêu cầu thao tác"},
    {"key": "agent.rag", "name": "Knowledge Agent (RAG)", "kind": "agent", "scope": "conversation", "uses_llm": True, "actions": [],
     "description": "Trả lời chính sách / FAQ từ tài liệu (hybrid search + rerank).", "trigger": "Intent policy_faq"},
    # ---- workflow trong hội thoại
    {"key": "case_resolution", "name": "Autonomous Case Resolution", "kind": "workflow", "scope": "conversation", "uses_llm": False,
     "actions": ["refund.create", "exchange.request", "warranty.request", "order.cancel", "order.change_address"],
     "description": "Tự giải quyết yêu cầu từ đầu đến cuối: xác thực, tra đơn, so sánh phương án, đề xuất, chờ khách xác nhận, "
                    "thực hiện qua Action Gateway, theo dõi phê duyệt.",
     "trigger": "Khách yêu cầu hoàn tiền / đổi / bảo hành / huỷ đơn / đổi địa chỉ, hoặc đang có ca chờ khách phản hồi"},
    {"key": "counterfactual", "name": "Counterfactual Analysis", "kind": "workflow", "scope": "conversation, operations", "uses_llm": False,
     "actions": [], "description": "Mô phỏng và so sánh mọi phương án hợp chính sách (thời gian, tiền khách mất, phê duyệt, rủi ro).",
     "trigger": "Trong ca hoàn tiền / đổi / bảo hành / huỷ đơn trước khi đề xuất; nhân viên chạy cho một đơn bất kỳ"},
    {"key": "semantic_cache", "name": "Semantic Cache", "kind": "workflow", "scope": "conversation", "uses_llm": False, "actions": [],
     "description": "Câu hỏi gần nghĩa với câu đã trả lời thì dùng lại câu trả lời, bỏ qua agent và LLM.",
     "trigger": "Câu hỏi chính sách / hướng dẫn tự đứng được, không chứa dữ liệu cá nhân"},
    # ---- workflow vận hành (Supervisor vận hành quyết định khi nào chạy)
    {"key": "proactive_support", "name": "Proactive Customer Support", "kind": "workflow", "scope": "operations, conversation",
     "uses_llm": False, "actions": ["notification.send"],
     "description": "Chủ động phát hiện đơn giao trễ, đơn treo, lỗi đã biết, SLA hoàn tiền / phê duyệt / chờ nhân viên, khách khiếu nại "
                    "nhiều lần; đề xuất thông báo (nhân viên duyệt) và nhắc khéo khi khách nhắn tới.",
     "trigger": "Định kỳ theo chu kỳ, hoặc sớm hơn khi có đơn quá hạn giao chưa được cảnh báo"},
    {"key": "root_cause", "name": "Root Cause Analysis", "kind": "workflow", "scope": "operations", "uses_llm": "optional", "actions": [],
     "description": "Gom khiếu nại / sự cố từ mọi nguồn, nhóm theo sản phẩm, vận chuyển, lỗi hệ thống, chủ đề; so với kỳ trước.",
     "trigger": "Khiếu nại 24 giờ vượt ngưỡng hoặc tăng mạnh (có thời gian nghỉ giữa hai lần), hoặc nhân viên hỏi"},
    {"key": "knowledge_gaps", "name": "Knowledge Gap Discovery", "kind": "workflow", "scope": "operations", "uses_llm": False, "actions": [],
     "description": "Tìm câu hỏi bot chưa trả lời được / bị 👎, đo độ phủ tài liệu, gom nhóm, chỉ ra từ khoá thiếu và tài liệu cần bổ sung.",
     "trigger": "Đủ số câu chưa trả lời được kể từ lần trước, hoặc định kỳ 24 giờ"},
]


def by_key(key: str) -> dict | None:
    return next((c for c in CAPABILITIES if c["key"] == key), None)
