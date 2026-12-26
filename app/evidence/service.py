"""Bằng chứng ảnh / video của khách: tiếp nhận (Web Chat + Telegram dùng chung), xử lý, đối chiếu, duyệt, nhật ký kiểm toán.

    ingest(file) -> kiểm tra (loại theo nội dung, dung lượng, độ dài video) -> lưu riêng tư -> metadata / ảnh thu nhỏ / frame video
                 -> OCR + hiểu ảnh (Gemini, vision.py) -> gắn đơn / loại yêu cầu -> đối chiếu (verify.py) -> chờ nhân viên duyệt

Bản ghi lưu ở kho `evidence` (PostgreSQL hoặc RAM + JSONL). Mỗi thao tác (tải lên, xử lý, đối chiếu, xem file, duyệt / từ chối,
xử lý lại) được ghi vào `audit` của bản ghi: ai, lúc nào, làm gì.

Không có thao tác tiền nào ở đây: duyệt bằng chứng chỉ xác nhận bằng chứng hợp lệ; hoàn tiền / bảo hành vẫn đi qua Action
Gateway với quy tắc phê duyệt của nó.
"""
from __future__ import annotations

import logging
from typing import Any

from app.config import get_settings
from app.data_store import get_store
from app.evidence import storage, verify as V, vision
from app.evidence.storage import EvidenceFileError
from app.guardrails import mask_pii
from app.observability import tracing
from app.persistence import get_persistence

log = logging.getLogger(__name__)

REVIEW_STATUSES = ("pending", "approved", "rejected", "more_info_requested")
CASE_PURPOSE = {"refund": "refund", "exchange": "refund", "warranty_claim": "warranty"}


def _repo():
    return get_persistence().evidence


def _now() -> str:
    return get_settings().now().isoformat(timespec="seconds")


def _audit(ev: dict, event: str, by: str, detail: Any = None) -> list[dict]:
    return [*(ev.get("audit") or []), {"at": _now(), "event": event, "by": by, **({"detail": detail} if detail is not None else {})}]


# ------------------------------------------------------------------ truy vấn
def get(evidence_id: str) -> dict | None:
    return _repo().get(evidence_id)


def list_all(limit: int = 500) -> list[dict]:
    return sorted(_repo().list(limit), key=lambda e: e.get("created_at") or "", reverse=True)


def for_thread(user_id: str, order_id: str | None = None) -> list[dict]:
    return [e for e in list_all(2000) if e.get("user_id") == user_id and (order_id is None or e.get("order_id") == order_id)]


def for_customer(customer_id: str) -> list[dict]:
    return [e for e in list_all(2000) if e.get("customer_id") == customer_id]


def can_access(ev: dict, *, user_id: str | None = None, customer_id: str | None = None) -> bool:
    """Khách chỉ xem bằng chứng của chính mình: cùng hội thoại, hoặc cùng tài khoản đã xác thực."""
    return bool((user_id and ev.get("user_id") == user_id) or (customer_id and ev.get("customer_id") == customer_id))


# ------------------------------------------------------------------ tiếp nhận
def check_quota(user_id: str) -> None:
    n = len(for_thread(user_id))
    if n >= get_settings().evidence_max_files_per_conversation:
        raise EvidenceFileError(f"Mỗi cuộc trò chuyện gửi tối đa {get_settings().evidence_max_files_per_conversation} file bằng chứng")


def _infer_links(user_id: str, customer_id: str | None, order_id: str | None, purpose: str | None) -> tuple[str | None, str | None, str | None]:
    """Gắn đơn / loại yêu cầu / ca: ưu tiên giá trị khách chọn, sau đó ca xử lý đang mở của hội thoại."""
    from app.workflows import case_resolution
    case = case_resolution.open_case_for(user_id)
    oid = (order_id or "").strip().upper() or (case or {}).get("order_id")
    if not purpose and case:
        purpose = CASE_PURPOSE.get(case.get("type"))
        if case.get("reason") in ("wrong_item", "damaged_in_shipping"):
            purpose = case["reason"]
    return oid or None, purpose if purpose in V.PURPOSES else None, (case or {}).get("case_id")


def ingest(data: bytes, *, user_id: str, customer_id: str | None, channel: str, caption: str = "", order_id: str | None = None,
           purpose: str | None = None, source: dict | None = None, actor: str | None = None) -> dict:
    """Nhận một file bằng chứng. Raise EvidenceFileError nếu file không hợp lệ (không lưu gì)."""
    kind = storage.validate(data)
    check_quota(user_id)
    import hashlib
    digest = hashlib.sha256(data).hexdigest()
    dup = next((e for e in for_thread(user_id) if e.get("sha256") == digest), None)
    if dup:
        return {**dup, "duplicate": True}
    oid, purpose, case_id = _infer_links(user_id, customer_id, order_id, purpose)
    who = actor or (f"customer:{customer_id}" if customer_id else f"guest:{user_id}")
    ev = _repo().add({
        "customer_id": customer_id, "user_id": user_id, "channel": channel, "order_id": oid, "purpose": purpose or "support",
        "case_id": case_id, "caption": mask_pii(caption or "")[:500], "status": "processing", "review_status": "pending",
        "sha256": digest, "files": [], "source": {k: str(v)[:120] for k, v in (source or {}).items()},
        "created_at": _now(), "updated_at": _now(), "audit": [],
    })
    eid = ev["evidence_id"]
    with tracing.observe("evidence.ingest", as_type="span", input={"evidence_id": eid, "kind": kind[0], "size": len(data), "channel": channel},
                         metadata={"purpose": purpose, "order_id": oid}) as obs:
        try:
            ev = _process(ev, data, kind, who)
        except EvidenceFileError as e:  # file hỏng / video quá dài: xoá file, đánh dấu bị từ chối
            storage.remove(eid)
            ev = _repo().update(eid, {"status": "rejected_file", "error": str(e), "files": [], "updated_at": _now(),
                                      "audit": _audit(ev, "file_rejected", "system", str(e))})
            obs.update(level="WARNING", status_message=str(e))
            raise
        obs.update(output={"status": ev["status"], "type": (ev.get("extraction") or {}).get("evidence_type"),
                           "verification": (ev.get("verification") or {}).get("status")})
    return ev


def _process(ev: dict, data: bytes, kind: tuple[str, str], who: str) -> dict:
    s = get_settings()
    eid = ev["evidence_id"]
    audit = _audit(ev, "uploaded", who, {"kind": kind[0], "size": len(data), "sha256": ev["sha256"][:16]})
    saved = storage.store(eid, data, kind)
    images, times = [], None
    if kind[0] == "image":
        saved["metadata"] = storage.image_metadata(data)
        thumb = storage.store(eid, storage.thumbnail(data), ("image", "jpg"))
        saved["thumb"] = thumb["name"]
        images = [(storage.analysis_image(data), "ảnh khách gửi")]
    else:
        saved["metadata"], frames = storage.process_video(eid, data, kind[1], s.evidence_video_frames)
        saved["frames"] = frames
        saved["thumb"] = frames[0]["name"]
        times = [f["t"] for f in frames]
        images = [(storage.read(eid, f["name"]), f"khung hình giây {f['t']}") for f in frames]
    audit = _audit({"audit": audit}, "processed", "system", {"frames": len(saved.get("frames") or []),
                                                               "metadata": {k: v for k, v in saved["metadata"].items() if k in ("width", "height", "duration_s", "has_gps")}})
    changes: dict[str, Any] = {"files": [saved], "updated_at": _now()}
    try:
        extraction = vision.analyze(images, caption=ev.get("caption") or "", frame_times=times)
        changes.update(extraction=extraction, status="processed")
        audit = _audit({"audit": audit}, "extracted", f"model:{s.evidence_vision_model}",
                       {"type": extraction["evidence_type"], "fields": len(extraction["fields"])})
    except vision.VisionUnavailable as e:
        changes.update(extraction=None, status="needs_manual_review", error=str(e)[:200])
        audit = _audit({"audit": audit}, "extraction_unavailable", "system", str(e)[:200])
    # gắn đơn theo mã đọc được trên chứng từ nếu khách chưa chọn đơn (chỉ đơn của chính khách)
    if not ev.get("order_id") and ev.get("customer_id") and changes.get("extraction"):
        mine = {o["order_id"] for o in get_store().orders_of(ev["customer_id"], limit=50)}
        for f in changes["extraction"]["fields"]:
            code = "".join(f["value"].upper().split())
            if f["field"] in ("order_id", "invoice_number") and code in mine:
                changes["order_id"] = code
                audit = _audit({"audit": audit}, "order_linked", "system", {"order_id": code, "from": f["field"]})
                break
    ev = _repo().update(eid, {**changes, "audit": audit})
    return refresh_verification(ev)


def refresh_verification(ev: dict, by: str = "system") -> dict:
    """Đối chiếu lại bằng chứng (và các bằng chứng cùng hội thoại + đơn: phần 'còn thiếu' tính theo cả ca)."""
    siblings = [e for e in for_thread(ev["user_id"], ev.get("order_id")) if e["evidence_id"] != ev["evidence_id"] and e.get("files")]
    result = V.verify(ev, siblings)
    ev = _repo().update(ev["evidence_id"], {"verification": result, "updated_at": _now(),
                                            "audit": _audit(ev, "verified", by, {"status": result["status"], **result["counts"],
                                                                                 "missing": [m["item"] for m in result["missing"]]})})
    for sib in siblings:  # cập nhật phần còn thiếu của các bằng chứng cùng ca (không ghi audit lặp)
        others = [e for e in siblings if e["evidence_id"] != sib["evidence_id"]] + [ev]
        _repo().update(sib["evidence_id"], {"verification": V.verify(sib, others)})
    return ev


# ------------------------------------------------------------------ nhân viên
def review(evidence_id: str, staff: dict, decision: str, note: str | None = None) -> dict:
    """Nhân viên duyệt / từ chối / yêu cầu bổ sung. Không thực hiện hoàn tiền: chỉ ghi kết luận về bằng chứng."""
    if decision not in REVIEW_STATUSES[1:]:
        raise ValueError("Quyết định không hợp lệ")
    ev = get(evidence_id)
    if not ev:
        raise LookupError(evidence_id)
    return _repo().update(evidence_id, {"review_status": decision, "review": {"by": staff["username"], "at": _now(), "note": (note or "")[:500]},
                                        "updated_at": _now(), "audit": _audit(ev, f"review_{decision}", f"staff:{staff['username']}", note)})


def reprocess(evidence_id: str, staff: dict) -> dict:
    """Phân tích lại (vd. sau khi hết quota) từ file gốc đã lưu."""
    ev = get(evidence_id)
    if not ev or not ev.get("files"):
        raise LookupError(evidence_id)
    f = ev["files"][0]
    images = ([(storage.analysis_image(storage.read(evidence_id, f["name"])), "ảnh khách gửi")] if f["kind"] == "image" else
              [(storage.read(evidence_id, fr["name"]), f"khung hình giây {fr['t']}") for fr in f.get("frames") or []])
    times = None if f["kind"] == "image" else [fr["t"] for fr in f.get("frames") or []]
    try:
        extraction = vision.analyze(images, caption=ev.get("caption") or "", frame_times=times)
        changes = {"extraction": extraction, "status": "processed", "error": None}
    except vision.VisionUnavailable as e:
        changes = {"status": "needs_manual_review", "error": str(e)[:200]}
    ev = _repo().update(evidence_id, {**changes, "updated_at": _now(), "audit": _audit(ev, "reprocessed", f"staff:{staff['username']}",
                                                                                         changes.get("error"))})
    return refresh_verification(ev, f"staff:{staff['username']}")


def link_order(evidence_id: str, order_id: str, purpose: str | None, staff: dict) -> dict:
    ev = get(evidence_id)
    if not ev:
        raise LookupError(evidence_id)
    changes = {"order_id": order_id.strip().upper() or None}
    if purpose in V.PURPOSES:
        changes["purpose"] = purpose
    ev = _repo().update(evidence_id, {**changes, "audit": _audit(ev, "relinked", f"staff:{staff['username']}", changes)})
    return refresh_verification(ev, f"staff:{staff['username']}")


def record_view(ev: dict, viewer: str, name: str) -> None:
    """Nhật ký xem file bằng chứng (nhân viên mở ảnh hoá đơn / serial của khách)."""
    _repo().update(ev["evidence_id"], {"audit": _audit(ev, "file_viewed", viewer, name)})


# ------------------------------------------------------------------ hiển thị / agent
def file_links(ev: dict) -> list[dict]:
    out = []
    for f in ev.get("files") or []:
        item = {"kind": f["kind"], "content_type": f["content_type"], "size": f["size"], "metadata": f.get("metadata"),
                "url": storage.signed_url(ev["evidence_id"], f["name"]),
                "thumb_url": storage.signed_url(ev["evidence_id"], f["thumb"]) if f.get("thumb") else None,
                "frames": [{"t": fr["t"], "url": storage.signed_url(ev["evidence_id"], fr["name"])} for fr in f.get("frames") or []]}
        out.append(item)
    return out


def customer_view(ev: dict) -> dict:
    """Khách xem: trạng thái + tóm tắt + loại bằng chứng còn thiếu; không có tín hiệu nghi vấn / ghi chú nội bộ."""
    ext, ver = ev.get("extraction") or {}, ev.get("verification") or {}
    return {"evidence_id": ev["evidence_id"], "created_at": ev.get("created_at"), "status": ev.get("status"), "order_id": ev.get("order_id"),
            "type": ext.get("evidence_type"), "summary": ext.get("summary"), "review_status": ev.get("review_status"),
            "missing": [m["label"] for m in ver.get("missing") or []], "files": file_links(ev), "duplicate": ev.get("duplicate", False)}


def staff_view(ev: dict) -> dict:
    return {**{k: v for k, v in ev.items() if k not in ("sha256",)}, "files": file_links(ev)}


def agent_brief(ev: dict) -> dict:
    """Thông tin cho agent: metadata + kết quả trích xuất / đối chiếu + tham chiếu file (mã bằng chứng), không có nội dung file."""
    from app.guardrails import strip_injections
    ext, ver = ev.get("extraction") or {}, ev.get("verification") or {}

    def clean(v):  # chữ đọc từ ảnh là nội dung KHÔNG TIN CẬY: lược câu giống lệnh điều khiển bot trước khi đưa cho agent
        return strip_injections(v)[0] if isinstance(v, str) else v

    return {"evidence_id": ev["evidence_id"], "order_id": ev.get("order_id"), "purpose": ev.get("purpose"), "status": ev.get("status"),
            "review_status": ev.get("review_status"), "type": ext.get("evidence_type"), "summary": clean(ext.get("summary")),
            "files": [{"ref": f"{ev['evidence_id']}/{f['name']}", "kind": f["kind"], "duration_s": (f.get("metadata") or {}).get("duration_s")}
                      for f in ev.get("files") or []],
            "fields": [{**{k: f[k] for k in ("field", "confidence", "status", "reason")}, "value": clean(f["value"])} for f in ver.get("fields") or []],
            "damage": {**ext["damage"], "description": clean(ext["damage"].get("description"))} if ext.get("damage") else None,
            "verification": ver.get("status"),
            "missing": [m["label"] for m in ver.get("missing") or []],
            "signals": [sg["detail"] for sg in ver.get("signals") or [] if sg.get("severity") in ("medium", "high")],
            "note": ver.get("note")}


def context_line(user_id: str | None) -> str:
    """Một đoạn ngắn đưa vào ngữ cảnh của Router / agent / Supervisor: khách đã gửi bằng chứng gì trong hội thoại."""
    if not user_id:
        return ""
    evs = [e for e in for_thread(user_id) if e.get("status") != "rejected_file"][:5]
    if not evs:
        return ""
    parts = []
    for e in evs:
        ext, ver = e.get("extraction") or {}, e.get("verification") or {}
        parts.append(f"{e['evidence_id']} ({ext.get('evidence_type') or 'chưa phân tích'}, đơn {e.get('order_id') or 'chưa gắn'}, "
                     f"đối chiếu: {ver.get('status') or e.get('status')}, nhân viên: {e.get('review_status')})")
    return ("\nBằng chứng khách đã gửi trong hội thoại: " + "; ".join(parts)
            + ". Dùng tool get_evidence để xem chi tiết. Ảnh chỉ là bằng chứng bổ sung, không tự kết luận đủ điều kiện hoàn tiền / bảo hành.")
