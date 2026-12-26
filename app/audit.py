"""Nhật ký bảo mật tập trung (bảng audit_log, revision 0002): ai làm gì, với đối tượng nào, lúc nào, từ IP nào, kết quả ra sao.

Ghi: đăng nhập nhân viên / khách (thành công + thất bại), đăng ký, đổi mật khẩu, quản lý tài khoản nhân viên, thao tác quản
trị (sản phẩm, đơn, phiếu, hoàn tiền, tiếp quản hội thoại, xoá cache, chạy đánh giá), lần nhân viên bị từ chối quyền (403).
Chi tiết đi qua mask_data (không ghi mật khẩu / token / khoá / SĐT / email). Ghi lỗi không bao giờ làm hỏng request.
Thao tác có tiền có nhật ký riêng chi tiết hơn ở Action Gateway (action_requests.history); bằng chứng ở evidence.audit.
"""
from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)
OUTCOMES = ("ok", "failed", "denied")


def record(actor: str, action: str, *, target: str | None = None, outcome: str = "ok", ip: str | None = None,
           detail: dict | None = None, customer_id: str | None = None) -> None:
    from app.config import get_settings
    from app.observability.tracing import mask_data
    from app.persistence import get_persistence
    try:
        get_persistence().audit.add({
            "status": outcome if outcome in OUTCOMES else "ok", "customer_id": customer_id,
            "created_at": get_settings().now().isoformat(timespec="seconds"), "actor": actor[:120], "action": action[:80],
            "target": (target or "")[:200] or None, "ip": ip, "detail": mask_data(detail or {}),
        })
    except Exception:
        log.exception("Không ghi được nhật ký bảo mật (%s %s)", actor, action)


def ip_of(request: Any) -> str | None:
    try:
        return request.client.host if request and request.client else None
    except Exception:
        return None


def query(*, actor: str | None = None, action: str | None = None, outcome: str | None = None, limit: int = 200) -> list[dict]:
    from app.persistence import get_persistence
    rows = sorted(get_persistence().audit.list(5000), key=lambda r: r.get("created_at") or "", reverse=True)
    out = [r for r in rows if (not actor or actor.lower() in (r.get("actor") or "").lower())
           and (not action or (r.get("action") or "").startswith(action)) and (not outcome or r.get("status") == outcome)]
    return out[:limit]
