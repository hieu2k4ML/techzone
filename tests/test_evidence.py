"""Bằng chứng ảnh / video: kiểm tra file, lưu riêng tư + link ký, trích xuất (Gemini giả), đối chiếu verified / unverified /
conflicting / missing, quyền truy cập, Telegram, tool cho agent, không gửi file lên trace, không tự hoàn tiền."""
import io
import json
import shutil
import subprocess
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import gemini_llm
from app.config import get_settings
from app.data_store import get_store
from app.evidence import service, storage, verify
from app.main import app
from tests.factories import mk_customer, mk_order
from tests.test_checkout import login

client = TestClient(app)


def jpeg(color=(200, 30, 30), software: str | None = None, taken: str | None = None, size=(64, 48)) -> bytes:
    im = Image.new("RGB", size, color)
    exif = Image.Exif()
    if software:
        exif[0x0131] = software
    if taken:
        exif[0x0132] = taken
    out = io.BytesIO()
    im.save(out, "JPEG", exif=exif.tobytes())
    return out.getvalue()


@pytest.fixture
def vision(monkeypatch):
    """Gemini đa phương thức giả: trả kết quả cấu hình được, ghi lại phần đã gửi."""
    calls = []
    result = {"value": None}

    def fake(*, model, system, parts, schema, **kw):
        calls.append(parts)
        return result["value"]

    monkeypatch.setattr(get_settings(), "gemini_api_key", "AIza-test")
    monkeypatch.setattr(gemini_llm, "structured_parts", fake)
    return {"calls": calls, "set": lambda v: result.__setitem__("value", v)}


def extraction(*fields, evidence_type="invoice", damage=False):
    return {"evidence_type": evidence_type, "summary": "test", "ocr_text": "...",
            "fields": [{"field": f, "value": v, "confidence": c, "source": {"image_index": 0, "region": "giữa"}} for f, v, c in fields],
            "damage": {"visible": damage, "description": "màn hình nứt" if damage else "", "severity": "moderate" if damage else "none",
                       "confidence": 0.8, "source": {"image_index": 0, "region": "màn hình"}},
            "quality_issues": []}


def customer_with_order(status="delivered", sku="AU-JBL-FLIP6"):
    h = login()
    me = client.get("/customer/me", headers=h).json()
    o = mk_order(me["customer_id"], status=status, items=((sku, 1),), delivered_days_ago=3 if status == "delivered" else None,
                 created_days_ago=5)
    return h, me, o


def upload(h, data: bytes, **params):
    return client.post("/customer/evidence", content=data, headers={**h, "Content-Type": "application/octet-stream"}, params=params)


# ------------------------------------------------------------------ kiểm tra file
def test_validate_rejects_bad_files(monkeypatch):
    with pytest.raises(storage.EvidenceFileError, match="Chỉ nhận"):
        storage.validate(b"MZ\x90\x00 fake exe renamed .jpg")
    with pytest.raises(storage.EvidenceFileError, match="Chỉ nhận"):
        storage.validate(b"GIF89a....")
    with pytest.raises(storage.EvidenceFileError, match="rỗng"):
        storage.validate(b"")
    monkeypatch.setattr(get_settings(), "evidence_max_image_mb", 0)
    with pytest.raises(storage.EvidenceFileError, match="tối đa"):
        storage.validate(jpeg())
    assert storage.sniff(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 8) == ("video", "mp4")
    assert storage.sniff(b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 8) == ("video", "mov")


def test_upload_requires_login_and_own_order(vision):
    vision["set"](extraction())
    assert upload({}, jpeg()).status_code == 401
    h, me, o = customer_with_order()
    other = mk_order(mk_customer()["customer_id"], status="delivered", delivered_days_ago=2)
    assert upload(h, jpeg(), order_id=other["order_id"]).status_code == 404  # không gắn bằng chứng vào đơn của người khác
    r = upload(h, b"not an image at all")
    assert r.status_code == 422 and "Chỉ nhận" in r.json()["detail"]


# ------------------------------------------------------------------ trích xuất + đối chiếu
def test_invoice_verified_against_order_and_payment(vision):
    h, me, o = customer_with_order()
    day = o["created_at"][:10]
    vision["set"](extraction(("order_id", o["order_id"], 0.95), ("product_name", "Loa JBL Flip 6", 0.9),
                             ("purchase_date", f"{day[8:10]}/{day[5:7]}/{day[:4]}", 0.9), ("total_amount", f"{o['total']:,}đ".replace(",", "."), 0.9),
                             ("seller_name", "TECHZONE", 0.9)))
    r = upload(h, jpeg(), purpose="warranty", caption="hoá đơn của mình, sđt 0912345678")
    assert r.status_code == 201, r.text
    ev = service.get(r.json()["evidence_id"])
    assert ev["order_id"] == o["order_id"]  # gắn đơn theo mã đọc được trên hoá đơn (đơn của chính khách)
    assert "0912345678" not in ev["caption"]
    ver = ev["verification"]
    assert {f["field"]: f["status"] for f in ver["fields"]} == {"order_id": "verified", "product_name": "verified", "purchase_date": "verified",
                                                                 "total_amount": "verified", "seller_name": "verified"}
    assert ver["order"]["order_id"] == o["order_id"] and ver["requires_human_review"] is True
    assert {m["item"] for m in ver["missing"]} == {"serial_photo", "defect_photo"}  # bảo hành còn thiếu serial + ảnh lỗi
    assert ver["status"] == "partially_verified"
    assert ver["policy"]["warranty"][0]["in_warranty"] is True
    # ảnh gửi model là bản mã hoá lại (không EXIF), dạng inlineData
    parts = vision["calls"][-1]
    assert any("inlineData" in p for p in parts)
    view = r.json()
    assert view["files"][0]["url"].startswith("/evidence-files/") and "signals" not in view  # khách không thấy tín hiệu nội bộ


def test_conflicts_and_signals(vision):
    h, me, o = customer_with_order()
    stranger = mk_order(mk_customer()["customer_id"], status="delivered", delivered_days_ago=2)
    vision["set"](extraction(("order_id", stranger["order_id"], 0.9), ("product_name", "iPhone 16 Pro 256GB", 0.9),
                             ("seller_name", "Shop ABC", 0.8), ("imei", "123456789012345", 0.4), evidence_type="invoice"))
    r = upload(h, jpeg(software="Adobe Photoshop 25.0", taken="2020:01:01 10:00:00"), order_id=o["order_id"], purpose="refund")
    ver = service.get(r.json()["evidence_id"])["verification"]
    st = {f["field"]: f["status"] for f in ver["fields"]}
    assert st["order_id"] == "conflicting" and st["product_name"] == "conflicting" and st["seller_name"] == "conflicting"
    assert st["imei"] == "unverified"
    types = {s["type"] for s in ver["signals"]}
    assert {"foreign_order_document", "edited_with_software", "captured_before_purchase", "imei_checksum_failed"} <= types
    assert ver["status"] == "conflicting"
    assert {m["item"] for m in ver["missing"]} == {"defect_photo"}


def test_low_confidence_is_never_verified(vision):
    h, me, o = customer_with_order()
    vision["set"](extraction(("order_id", o["order_id"], 0.3)))
    r = upload(h, jpeg(), order_id=o["order_id"])
    f = service.get(r.json()["evidence_id"])["verification"]["fields"][0]
    assert f["status"] == "unverified" and "không chắc" in f["reason"]


def test_vision_unavailable_then_reprocess(vision, monkeypatch):
    h, me, o = customer_with_order()
    monkeypatch.setattr(get_settings(), "evidence_vision_enabled", False)
    r = upload(h, jpeg(color=(1, 2, 3)), order_id=o["order_id"], purpose="refund")
    ev = service.get(r.json()["evidence_id"])
    assert ev["status"] == "needs_manual_review" and ev["verification"]["status"] == "needs_manual_review"
    monkeypatch.setattr(get_settings(), "evidence_vision_enabled", True)
    vision["set"](extraction(("product_name", "JBL Flip 6", 0.9), evidence_type="product_defect", damage=True))
    out = client.post(f"/admin/evidence/{ev['evidence_id']}/reprocess").json()
    assert out["status"] == "processed" and out["verification"]["damage"]["status"] == "unverified"
    assert [a["event"] for a in out["audit"]][-2:] == ["reprocessed", "verified"]


def test_duplicate_and_bundle_missing(vision):
    h, me, o = customer_with_order()
    vision["set"](extraction(("product_name", "JBL Flip 6", 0.9), evidence_type="product_defect", damage=True))
    img = jpeg(color=(9, 9, 9))
    first = upload(h, img, order_id=o["order_id"], purpose="refund").json()
    assert first["missing"] == []  # ảnh lỗi + đơn: đủ cho yêu cầu hoàn tiền do lỗi
    again = upload(h, img, order_id=o["order_id"]).json()
    assert again["duplicate"] and again["evidence_id"] == first["evidence_id"]


# ------------------------------------------------------------------ quyền truy cập + link ký
def test_signed_file_links_and_access(vision):
    vision["set"](extraction())
    h, me, o = customer_with_order()
    r = upload(h, jpeg(), order_id=o["order_id"]).json()
    url = r["files"][0]["url"]
    got = client.get(url)
    assert got.status_code == 200 and got.headers["cache-control"] == "private, no-store" and got.content[:3] == b"\xff\xd8\xff"
    assert client.get(url.replace("sig=", "sig=0")).status_code == 403
    eid, name = url.split("/")[2], url.split("/")[3].split("?")[0]
    expired = int(time.time()) - 5
    assert client.get(f"/evidence-files/{eid}/{name}?exp={expired}&sig={storage.sign(eid, name, expired)}").status_code == 403
    exp = int(time.time()) + 60
    bad = "..%2F..%2F.env"
    assert client.get(f"/evidence-files/{eid}/{bad}?exp={exp}&sig={storage.sign(eid, '../../.env', exp)}").status_code in (403, 404)
    # khách khác không thấy bằng chứng này
    assert all(e["evidence_id"] != r["evidence_id"] for e in client.get("/customer/evidence", headers=login()).json())
    assert any(e["evidence_id"] == r["evidence_id"] for e in client.get("/customer/evidence", headers=h).json())
    assert not (get_settings().media_dir / r["evidence_id"]).exists()  # không nằm trong thư mục media công khai


def test_staff_review_is_audited_and_never_refunds(vision):
    vision["set"](extraction(("product_name", "JBL Flip 6", 0.9), evidence_type="product_defect", damage=True))
    h, me, o = customer_with_order()
    r = upload(h, jpeg(color=(5, 6, 7)), order_id=o["order_id"], purpose="refund").json()
    before = len(get_store().list_refund_requests(5000))
    detail = client.get(f"/admin/evidence/{r['evidence_id']}").json()
    assert detail["verification"]["order"]["order_id"] == o["order_id"]
    out = client.post(f"/admin/evidence/{r['evidence_id']}/review", json={"decision": "approved", "note": "ảnh rõ"}).json()
    assert out["review_status"] == "approved" and out["review"]["by"] == "admin"
    events = [a["event"] for a in out["audit"]]
    assert events[:2] == ["uploaded", "processed"] and "file_viewed" in events and events[-1] == "review_approved"
    assert len(get_store().list_refund_requests(5000)) == before  # duyệt bằng chứng không tạo / thực hiện hoàn tiền
    assert client.post(f"/admin/evidence/{r['evidence_id']}/review", json={"decision": "refund_now"}).status_code == 422
    listed = client.get("/admin/evidence", params={"review_status": "approved"}).json()
    assert any(x["evidence_id"] == r["evidence_id"] and x["thumb_url"] for x in listed)


# ------------------------------------------------------------------ video
@pytest.mark.skipif(not shutil.which(get_settings().ffmpeg_path), reason="cần ffmpeg")
def test_video_frames_and_duration_limit(vision, monkeypatch, tmp_path):
    src = tmp_path / "v.mp4"
    subprocess.run([get_settings().ffmpeg_path, "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=3:size=160x120:rate=10",
                    "-pix_fmt", "yuv420p", "-y", str(src)], check=True, timeout=60)
    vision["set"]({**extraction(("error_message", "Error 0x80", 0.8), evidence_type="screenshot"),
                   "fields": [{"field": "error_message", "value": "Error 0x80", "confidence": 0.8, "source": {"image_index": 2, "region": "giữa"}}]})
    h, me, o = customer_with_order()
    r = upload(h, src.read_bytes(), order_id=o["order_id"])
    assert r.status_code == 201, r.text
    ev = service.get(r.json()["evidence_id"])
    f = ev["files"][0]
    assert f["kind"] == "video" and 2.5 <= f["metadata"]["duration_s"] <= 3.5 and len(f["frames"]) == get_settings().evidence_video_frames
    times = [fr["t"] for fr in f["frames"]]
    assert ev["extraction"]["fields"][0]["source"]["video_time_s"] == times[2]  # nguồn: giây thứ mấy trong video
    assert sum("inlineData" in p for p in vision["calls"][-1]) == len(times)
    monkeypatch.setattr(get_settings(), "evidence_max_video_seconds", 1)
    r = upload(h, src.read_bytes() + b"\x00")  # khác hash để không bị coi là trùng
    assert r.status_code == 422 and "tối đa 1 giây" in r.json()["detail"]


# ------------------------------------------------------------------ Telegram
def test_telegram_parse_media():
    from app.channels.telegram import parse_update
    base = {"update_id": 1, "message": {"chat": {"id": 5, "type": "private"}, "from": {"id": 5}}}
    photo = {**base, "message": {**base["message"], "caption": "máy lỗi", "photo": [
        {"file_id": "small", "file_size": 100, "width": 90, "height": 90}, {"file_id": "big", "file_size": 9000, "width": 1280, "height": 960}]}}
    m = parse_update(photo)
    assert m.media["file_id"] == "big" and m.media["kind"] == "image" and m.caption == "máy lỗi"
    doc = parse_update({**base, "message": {**base["message"], "document": {"file_id": "d", "mime_type": "application/pdf"}}})
    assert doc.media is None and doc.unsupported
    vid = parse_update({**base, "message": {**base["message"], "video": {"file_id": "v", "file_size": 10, "duration": 5}}})
    assert vid.media["kind"] == "video" and vid.media["duration"] == 5


def test_telegram_media_flow(monkeypatch):
    import asyncio
    from app.channels.telegram import Incoming, TelegramBot
    sent, ingested = [], []

    class FakeClient:
        async def send_text(self, chat_id, text, reply_markup=None):
            sent.append(text)
            return True

        async def download(self, file_id, max_bytes):
            return jpeg()

        def typing(self, chat_id):
            import contextlib
            return contextlib.nullcontext() if False else _Noop()

    class _Noop:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    async def on_evidence(user_id, data, channel, **kw):
        ingested.append((user_id, len(data), kw["caption"]))
        return {"evidence_id": "EV00099", "files": [{"kind": "image"}]}

    chats = []

    async def on_chat(user_id, text, channel):
        chats.append(text)
        return {"reply": "ok", "intents": [], "agents": [], "escalated": False, "turn_id": None}

    async def seen(_):
        return True

    bot = TelegramBot(FakeClient(), on_chat=on_chat, on_link_phone=None, first_seen=seen, on_evidence=on_evidence)
    big = Incoming(1, 5, "tg_5", media={"file_id": "x", "kind": "image", "size": 50 * 1024 * 1024}, caption=None)
    asyncio.run(bot._handle(big))
    assert "tối đa" in sent[-1] and not ingested  # quá lớn: từ chối trước khi tải
    ok = Incoming(2, 5, "tg_5", media={"file_id": "y", "kind": "image", "size": 1000}, caption="màn hình bị sọc")
    asyncio.run(bot._handle(ok))
    assert ingested[-1][0] == "tg_5" and "EV00099" in sent[-2] and chats[-1] == "màn hình bị sọc"
    album = Incoming(3, 5, "tg_5", media={"file_id": "z", "kind": "image", "size": 1000}, media_group="g1")
    n = len(chats)
    asyncio.run(bot._handle(album))
    assert len(chats) == n  # ảnh trong album không chú thích: chỉ xác nhận, không chạy bot cho từng ảnh


# ------------------------------------------------------------------ agent + trace
def test_agent_tool_and_context(vision):
    from app.agents import _session_info
    from app.tools import ORDER_TOOLS, RAG_TOOLS, REFUND_TOOLS, TECH_TOOLS, ToolContext
    from app.tools.evidence_tools import get_evidence
    for tools in (ORDER_TOOLS, TECH_TOOLS, REFUND_TOOLS, RAG_TOOLS):
        assert "get_evidence" in {t.name for t in tools}
    vision["set"](extraction(("product_name", "JBL Flip 6", 0.9), evidence_type="product_defect", damage=True))
    h, me, o = customer_with_order()
    r = upload(h, jpeg(color=(3, 3, 3)), order_id=o["order_id"], purpose="refund").json()
    thread = f"cus_{me['customer_id']}"
    out = get_evidence(ToolContext(customer_id=me["customer_id"], channel_user_id=thread))
    assert out["count"] >= 1 and out["evidence"][0]["files"][0]["ref"].startswith(r["evidence_id"] + "/")
    assert "url" not in json.dumps(out)  # agent chỉ nhận tham chiếu file, không nhận link / nội dung
    assert get_evidence(ToolContext(customer_id=None, channel_user_id="web_khac000000"))["count"] == 0
    assert r["evidence_id"] in _session_info({"customer_id": me["customer_id"], "channel_user_id": thread})


def test_trace_never_contains_image_bytes():
    parts = [{"text": "Ảnh 0"}, {"inlineData": {"mimeType": "image/jpeg", "data": "QUJD" * 1000}}]
    traced = gemini_llm._trace_input({"systemInstruction": {"parts": [{"text": "s"}]}, "contents": [{"role": "user", "parts": parts}]})
    assert "QUJD" not in json.dumps(traced) and traced["messages"][0]["parts"][1] == {"media": "image/jpeg", "omitted": True}
    from app.observability import tracing
    assert "vision" in tracing.REDACT_OUTPUT_ROLES


def test_verify_helpers():
    assert verify.luhn_ok("490154203237518") and not verify.luhn_ok("490154203237519")
    assert verify._amount("2.590.000đ") == 2590000 and verify._amount("2,590,000") == 2590000
    assert verify._date("05/11/2026").day == 5 and verify._date("2026-11-05").month == 11
