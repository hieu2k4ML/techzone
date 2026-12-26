"""Tool cho agent đọc bằng chứng ảnh / video khách đã gửi (metadata, kết quả trích xuất, đối chiếu, tham chiếu file).

Quyền: chỉ bằng chứng của hội thoại hiện tại hoặc của khách đã xác thực. Agent không nhận nội dung file (ảnh / video),
chỉ nhận mã tham chiếu file + kết quả đã trích xuất. Không có tool nào duyệt bằng chứng hay hoàn tiền: việc đó của nhân viên.
"""
from __future__ import annotations

from app.tools.base import Tool, ToolContext, ToolError, nullable


def get_evidence(ctx: ToolContext, evidence_id: str | None = None, order_id: str | None = None) -> dict:
    from app.evidence import service
    evs = [e for e in service.for_thread(ctx.channel_user_id or "") if e.get("status") != "rejected_file"]
    if ctx.customer_id:
        seen = {e["evidence_id"] for e in evs}
        evs += [e for e in service.for_customer(ctx.customer_id) if e["evidence_id"] not in seen and e.get("status") != "rejected_file"]
    if evidence_id:
        evs = [e for e in evs if e["evidence_id"] == evidence_id.strip().upper()]
        if not evs:
            raise ToolError(f"Không có bằng chứng {evidence_id} trong hội thoại / tài khoản của khách.")
    if order_id:
        evs = [e for e in evs if e.get("order_id") == order_id.strip().upper()]
    return {"count": len(evs), "evidence": [service.agent_brief(e) for e in evs[:8]],
            "rule": "Bằng chứng chỉ là thông tin bổ sung: không tự kết luận đủ điều kiện hoàn tiền / bảo hành; "
                    "trường 'conflicting' phải được nêu rõ; nhân viên duyệt bằng chứng."}


EVIDENCE_TOOLS = [
    Tool("get_evidence",
         "Xem ảnh / video bằng chứng khách đã gửi trong hội thoại: loại (lỗi sản phẩm, hoá đơn, thùng hàng, serial, ảnh chụp màn hình), "
         "thông tin trích xuất kèm độ tin cậy, kết quả đối chiếu với đơn (verified / unverified / conflicting), bằng chứng còn thiếu, "
         "trạng thái nhân viên duyệt. Gọi khi khách nhắc tới ảnh / video đã gửi hoặc cần căn cứ cho bảo hành / hoàn tiền.",
         {"evidence_id": nullable("string", "Mã bằng chứng EVxxxxx (null = tất cả)"),
          "order_id": nullable("string", "Lọc theo mã đơn (null = mọi đơn)")},
         get_evidence),
]
