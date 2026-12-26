"""API bằng chứng ảnh / video.

Khách (đã đăng nhập):  POST /customer/evidence (thân request = nội dung file), GET /customer/evidence
Nhân viên:             GET /admin/evidence, GET /admin/evidence/{id}, POST .../review | .../reprocess | .../link
Xem file:              GET /evidence-files/{id}/{tên}?exp=&sig=  (link ký HMAC có hạn, chỉ API ở trên cấp sau khi kiểm tra quyền)

File bằng chứng không bao giờ được phục vụ công khai; phản hồi file có Cache-Control: private, no-store.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app import runtime
from app.auth import current_customer, current_staff
from app.config import get_settings
from app.evidence import service, storage
from app.evidence.verify import PURPOSES

customer_router = APIRouter(prefix="/customer/evidence", tags=["bằng chứng"])
admin_router = APIRouter(prefix="/admin/evidence", tags=["bằng chứng"], dependencies=[Depends(current_staff)])
files_router = APIRouter(tags=["bằng chứng"])


async def read_body(request: Request) -> bytes:
    s = get_settings()
    limit = max(s.evidence_max_image_mb, s.evidence_max_video_mb) * 1024 * 1024
    if int(request.headers.get("content-length") or 0) > limit:
        raise HTTPException(413, f"File tối đa {max(s.evidence_max_image_mb, s.evidence_max_video_mb)}MB")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise HTTPException(413, f"File tối đa {max(s.evidence_max_image_mb, s.evidence_max_video_mb)}MB")
    return bytes(data)


# ------------------------------------------------------------------ khách
@customer_router.post("", status_code=201)
async def upload(request: Request, order_id: str | None = Query(None, max_length=20, pattern=r"^[A-Za-z0-9]*$"),
                 purpose: str | None = Query(None), caption: str = Query("", max_length=500),
                 customer: dict = Depends(current_customer)):
    """Khách gửi một ảnh (JPG / PNG / WebP) hoặc video (MP4 / MOV / WebM) làm bằng chứng. Thân request là nội dung file."""
    if purpose and purpose not in PURPOSES:
        raise HTTPException(422, "Loại yêu cầu không hợp lệ")
    if order_id:
        from app.data_store import get_store
        o = get_store().get_order(order_id.strip().upper())
        if not o or o["customer_id"] != customer["customer_id"]:
            raise HTTPException(404, "Không tìm thấy đơn hàng")
    data = await read_body(request)
    try:
        ev = await runtime.ingest_evidence(f"cus_{customer['customer_id']}", data, "web", customer_id=customer["customer_id"],
                                           caption=caption, order_id=order_id, purpose=purpose,
                                           source={"filename": request.headers.get("x-filename", "")[:100]})
    except runtime.EvidenceRejected as e:
        raise HTTPException(422, str(e)) from None
    return service.customer_view(ev) | {"duplicate": bool(ev.get("duplicate"))}


@customer_router.get("")
def my_evidence(customer: dict = Depends(current_customer)):
    evs = {e["evidence_id"]: e for e in service.for_customer(customer["customer_id"])}
    evs.update({e["evidence_id"]: e for e in service.for_thread(f"cus_{customer['customer_id']}")})
    return [service.customer_view(e) for e in sorted(evs.values(), key=lambda e: e.get("created_at") or "", reverse=True)]


# ------------------------------------------------------------------ xem file (link ký)
@files_router.get("/evidence-files/{evidence_id}/{name}", include_in_schema=False)
def evidence_file(evidence_id: str, name: str, exp: int = Query(...), sig: str = Query(..., max_length=64)):
    if not storage.check_signature(evidence_id, name, exp, sig):
        raise HTTPException(403, "Link hết hạn hoặc không hợp lệ")
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff", "Content-Disposition": "inline",
               "Content-Security-Policy": "default-src 'none'"}
    ext = name.rsplit(".", 1)[-1].lower()
    media_type = storage.CONTENT_TYPES.get(ext, "application/octet-stream")
    try:
        path = storage.local_path(evidence_id, name)  # kho local: trả file trực tiếp (hỗ trợ tua video)
        if path:
            return FileResponse(path, media_type=media_type, headers=headers)
        data = storage.read(evidence_id, name)       # kho S3: đọc qua backend (bucket không mở công khai)
    except (storage.EvidenceFileError, KeyError):
        raise HTTPException(404, "Không có file") from None
    return Response(data, media_type=media_type, headers=headers)


# ------------------------------------------------------------------ nhân viên
@admin_router.get("")
def list_evidence(review_status: str | None = None, status: str | None = None, verification: str | None = None,
                  order_id: str | None = None, limit: int = Query(200, ge=1, le=1000)):
    out = []
    for e in service.list_all(2000):
        ver = (e.get("verification") or {}).get("status")
        if (review_status and e.get("review_status") != review_status) or (status and e.get("status") != status) \
                or (verification and ver != verification) or (order_id and e.get("order_id") != order_id.upper()):
            continue
        ext = e.get("extraction") or {}
        f0 = (e.get("files") or [{}])[0]
        out.append({"evidence_id": e["evidence_id"], "created_at": e.get("created_at"), "customer_id": e.get("customer_id"),
                    "customer_name": __import__("app.data_store", fromlist=["get_store"]).get_store().customer_name(e.get("customer_id")),
                    "user_id": e.get("user_id"), "channel": e.get("channel"), "order_id": e.get("order_id"), "purpose": e.get("purpose"),
                    "status": e.get("status"), "review_status": e.get("review_status"), "verification": ver,
                    "type": ext.get("evidence_type"), "summary": ext.get("summary"), "kind": f0.get("kind"),
                    "thumb_url": storage.signed_url(e["evidence_id"], f0["thumb"]) if f0.get("thumb") else None,
                    "missing": len((e.get("verification") or {}).get("missing") or []),
                    "conflicts": ((e.get("verification") or {}).get("counts") or {}).get("conflicting", 0)})
        if len(out) >= limit:
            break
    return out


@admin_router.get("/{evidence_id}")
def get_evidence(evidence_id: str, staff: dict = Depends(current_staff)):
    ev = service.get(evidence_id.upper())
    if not ev:
        raise HTTPException(404, "Không có bằng chứng này")
    service.record_view(ev, f"staff:{staff['username']}", "detail")  # nhật ký: nhân viên mở bằng chứng (kèm link file)
    return service.staff_view(service.get(ev["evidence_id"]))


class ReviewIn(BaseModel):
    decision: str = Field(pattern="^(approved|rejected|more_info_requested)$")
    note: str | None = Field(default=None, max_length=500)


@admin_router.post("/{evidence_id}/review")
def review_evidence(evidence_id: str, body: ReviewIn, staff: dict = Depends(current_staff)):
    """Kết luận của nhân viên về BẰNG CHỨNG. Không hoàn tiền: yêu cầu hoàn tiền / bảo hành duyệt riêng ở tab Phê duyệt."""
    try:
        ev = service.review(evidence_id.upper(), staff, body.decision, body.note)
    except LookupError:
        raise HTTPException(404, "Không có bằng chứng này") from None
    return service.staff_view(ev)


@admin_router.post("/{evidence_id}/reprocess")
async def reprocess_evidence(evidence_id: str, staff: dict = Depends(current_staff)):
    try:
        ev = await run_in_threadpool(service.reprocess, evidence_id.upper(), staff)
    except LookupError:
        raise HTTPException(404, "Không có bằng chứng này") from None
    return service.staff_view(ev)


class LinkIn(BaseModel):
    order_id: str = Field(default="", max_length=20, pattern=r"^[A-Za-z0-9]*$")
    purpose: str | None = None


@admin_router.post("/{evidence_id}/link")
def link_evidence(evidence_id: str, body: LinkIn, staff: dict = Depends(current_staff)):
    """Nhân viên gắn lại đơn / loại yêu cầu rồi đối chiếu lại (vd. khách gửi ảnh trước khi nói mã đơn)."""
    try:
        ev = service.link_order(evidence_id.upper(), body.order_id, body.purpose, staff)
    except LookupError:
        raise HTTPException(404, "Không có bằng chứng này") from None
    return service.staff_view(ev)
