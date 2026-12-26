from app.tools.base import Tool, ToolContext, ToolError
from app.tools.evidence_tools import EVIDENCE_TOOLS
from app.tools.order_tools import ORDER_TOOLS as _ORDER
from app.tools.product_tools import PRODUCT_TOOLS
from app.tools.rag_tools import RAG_TOOLS as _RAG
from app.tools.refund_tools import REFUND_TOOLS as _REFUND
from app.tools.tech_tools import TECH_TOOLS as _TECH

# Order / Tech / Refund / RAG agent đọc được bằng chứng ảnh / video khách gửi (get_evidence)
ORDER_TOOLS = [*_ORDER, *EVIDENCE_TOOLS]
TECH_TOOLS = [*_TECH, *EVIDENCE_TOOLS]
REFUND_TOOLS = [*_REFUND, *EVIDENCE_TOOLS]
RAG_TOOLS = [*_RAG, *EVIDENCE_TOOLS]

__all__ = ["Tool", "ToolContext", "ToolError", "ORDER_TOOLS", "PRODUCT_TOOLS", "RAG_TOOLS", "REFUND_TOOLS", "TECH_TOOLS", "EVIDENCE_TOOLS"]