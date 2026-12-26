"""Lưu trữ và xử lý file bằng chứng: kiểm tra, lưu riêng tư, metadata, ảnh thu nhỏ, tách frame video, link xem có ký.

- Nhận dạng loại file theo NỘI DUNG (chữ ký nhị phân), không tin tên file / Content-Type: ảnh JPG / PNG / WebP
  (dùng lại app.media.sniff), video MP4 / MOV / WebM. File khác bị từ chối.
- Giới hạn dung lượng ảnh / video, độ dài video (ffprobe) theo cấu hình.
- Lưu ở EVIDENCE_DIR/<mã bằng chứng>/ với tên ngẫu nhiên do server sinh. Thư mục KHÔNG được phục vụ công khai:
  chỉ tải qua link ký HMAC có hạn (signed_url) do API cấp sau khi kiểm tra quyền.
- File gốc giữ nguyên (giá trị bằng chứng). Ảnh thu nhỏ / frame cho dashboard được mã hoá lại nên không còn EXIF / GPS.
- Metadata: kích thước, EXIF (thời điểm chụp, hãng / đời máy, phần mềm chỉnh sửa, CÓ / KHÔNG có GPS; không lưu toạ độ).
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import logging
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

from app import media
from app.config import get_settings

log = logging.getLogger(__name__)

IMAGE_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
VIDEO_TYPES = {"mp4": "video/mp4", "mov": "video/quicktime", "webm": "video/webm"}
CONTENT_TYPES = {**IMAGE_TYPES, **VIDEO_TYPES}


class EvidenceFileError(Exception):
    """File không hợp lệ / vượt giới hạn: thông điệp hiển thị được cho khách."""


def sniff(data: bytes) -> tuple[str, str] | None:
    """(loại, đuôi): ('image', 'jpg') / ('video', 'mp4')... theo chữ ký nhị phân; None nếu không nhận."""
    ext = media.sniff(data)
    if ext:
        return "image", ext
    if data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand == b"qt  ":
            return "video", "mov"
        if brand in (b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ", b"dash", b"3gp4", b"3gp5", b"MSNV"):
            return "video", "mp4"
        return None
    if data[:4] == b"\x1a\x45\xdf\xa3":  # EBML (WebM / Matroska)
        return ("video", "webm") if b"webm" in data[:64] else None
    return None


def validate(data: bytes) -> tuple[str, str]:
    s = get_settings()
    if not data:
        raise EvidenceFileError("File rỗng")
    kind = sniff(data)
    if not kind:
        raise EvidenceFileError("Chỉ nhận ảnh JPG / PNG / WebP hoặc video MP4 / MOV / WebM")
    limit = s.evidence_max_image_mb if kind[0] == "image" else s.evidence_max_video_mb
    if len(data) > limit * 1024 * 1024:
        raise EvidenceFileError(f"{'Ảnh' if kind[0] == 'image' else 'Video'} tối đa {limit}MB")
    return kind


def _blobs():
    from app.blobstore import get_store
    return get_store("evidence")


def key(evidence_id: str, name: str) -> str:
    """Khoá của file trong kho bằng chứng (<mã bằng chứng>/<tên>); chặn ../, dấu / và tên lạ."""
    if not evidence_id.startswith("EV") or not evidence_id[2:].isdigit():
        raise EvidenceFileError("Mã bằng chứng không hợp lệ")
    if not name or "/" in name or "\\" in name or name.startswith(".") or ".." in name or len(name) > 80:
        raise EvidenceFileError("Tên file không hợp lệ")
    return f"{evidence_id}/{name}"


def put(evidence_id: str, name: str, data: bytes) -> None:
    _blobs().put(key(evidence_id, name), data, CONTENT_TYPES.get(name.rsplit(".", 1)[-1], "application/octet-stream"))


def read(evidence_id: str, name: str) -> bytes:
    from app.blobstore import BlobNotFound
    try:
        return _blobs().get(key(evidence_id, name))
    except BlobNotFound:
        raise EvidenceFileError("Không có file") from None


def local_path(evidence_id: str, name: str) -> Path | None:
    """Đường dẫn trên đĩa nếu kho là local (trả file trực tiếp), None nếu kho là S3."""
    return _blobs().local_path(key(evidence_id, name))


def store(evidence_id: str, data: bytes, kind: tuple[str, str]) -> dict:
    name = f"{secrets.token_hex(8)}.{kind[1]}"
    put(evidence_id, name, data)
    return {"name": name, "kind": kind[0], "ext": kind[1], "content_type": CONTENT_TYPES[kind[1]], "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}


# ------------------------------------------------------------------ ảnh
_EXIF_TAGS = {0x010F: "make", 0x0110: "model", 0x0131: "software", 0x0132: "datetime", 0x9003: "datetime_original"}


def image_metadata(data: bytes) -> dict:
    from PIL import Image, UnidentifiedImageError
    try:
        with Image.open(io.BytesIO(data)) as im:
            meta = {"width": im.width, "height": im.height, "format": im.format}
            exif = im.getexif()
            for tag, key in _EXIF_TAGS.items():
                v = exif.get(tag) or (exif.get_ifd(0x8769).get(tag) if tag == 0x9003 else None)
                if v:
                    meta[key] = str(v).strip("\x00 ")[:80]
            meta["has_gps"] = bool(exif.get_ifd(0x8825)) if exif else False
            return meta
    except (UnidentifiedImageError, OSError, ValueError) as e:
        raise EvidenceFileError("Ảnh hỏng hoặc không đọc được") from e


def thumbnail(src: bytes, max_side: int = 640) -> bytes:
    """Ảnh JPEG thu nhỏ, mã hoá lại (không mang EXIF / GPS) cho dashboard và phân tích."""
    from PIL import Image, ImageOps
    with Image.open(io.BytesIO(src)) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((max_side, max_side))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=85)
        return out.getvalue()


def analysis_image(src: bytes, max_side: int = 1600) -> bytes:
    """Bản dùng để gửi model đọc chữ: đủ nét cho OCR, không EXIF."""
    return thumbnail(src, max_side)


# ------------------------------------------------------------------ video
def _run(cmd: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    except FileNotFoundError as e:
        raise EvidenceFileError("Máy chủ chưa cài ffmpeg nên chưa xử lý được video") from e
    except subprocess.TimeoutExpired as e:
        raise EvidenceFileError("Xử lý video quá lâu") from e


def video_metadata(path: Path) -> dict:
    s = get_settings()
    out = _run([s.ffprobe_path, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 30)
    if out.returncode:
        raise EvidenceFileError("Video hỏng hoặc không đọc được")
    info = json.loads(out.stdout or b"{}")
    fmt = info.get("format") or {}
    v = next((st for st in info.get("streams") or [] if st.get("codec_type") == "video"), None)
    if not v:
        raise EvidenceFileError("File không có hình ảnh video")
    duration = float(fmt.get("duration") or v.get("duration") or 0)
    tags = fmt.get("tags") or {}
    return {"duration_s": round(duration, 2), "width": v.get("width"), "height": v.get("height"), "codec": v.get("codec_name"),
            "has_audio": any(st.get("codec_type") == "audio" for st in info.get("streams") or []),
            "creation_time": tags.get("creation_time"), "encoder": (tags.get("encoder") or "")[:60] or None,
            "has_gps": any("location" in k.lower() for k in tags)}


def process_video(evidence_id: str, data: bytes, ext: str, n: int) -> tuple[dict, list[dict]]:
    """Kiểm tra độ dài (ffprobe) rồi tách n frame trải đều (bỏ đầu / cuối) thành JPEG, lưu vào kho bằng chứng.
    ffmpeg cần file trên đĩa: video được ghi ra thư mục tạm (xoá ngay sau đó) để chạy được cả khi kho là S3.
    Trả về (metadata, [{name, t}])."""
    s = get_settings()
    with tempfile.TemporaryDirectory(prefix="evidence_") as tmp:
        video = Path(tmp) / f"in.{ext}"
        video.write_bytes(data)
        meta = video_metadata(video)
        if meta["duration_s"] > s.evidence_max_video_seconds:
            raise EvidenceFileError(f"Video tối đa {s.evidence_max_video_seconds} giây")
        frames = []
        for i in range(n):
            t = round(meta["duration_s"] * (i + 1) / (n + 1), 2)
            dest = Path(tmp) / f"f{i}.jpg"
            out = _run([s.ffmpeg_path, "-v", "error", "-ss", str(t), "-i", str(video), "-frames:v", "1", "-vf", "scale='min(1280,iw)':-2",
                        "-q:v", "3", "-y", str(dest)], 60)
            if out.returncode or not dest.exists():
                log.warning("Không tách được frame %ss của %s", t, evidence_id)
                continue
            name = f"frame_{i + 1}_{secrets.token_hex(4)}.jpg"
            put(evidence_id, name, dest.read_bytes())
            frames.append({"name": name, "t": t})
    if not frames:
        raise EvidenceFileError("Không tách được hình từ video")
    return meta, frames


# ------------------------------------------------------------------ link xem file có ký
def _secret() -> bytes:
    from app.auth import _secret as jwt_secret
    return (jwt_secret() + ":evidence").encode()


def sign(evidence_id: str, name: str, exp: int) -> str:
    return hmac.new(_secret(), f"{evidence_id}/{name}/{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def signed_url(evidence_id: str, name: str) -> str:
    exp = int(time.time()) + get_settings().evidence_link_ttl_seconds
    return f"/evidence-files/{evidence_id}/{name}?exp={exp}&sig={sign(evidence_id, name, exp)}"


def check_signature(evidence_id: str, name: str, exp: int, sig: str) -> bool:
    return exp >= time.time() and hmac.compare_digest(sign(evidence_id, name, exp), sig or "")


def remove(evidence_id: str) -> None:
    key(evidence_id, "x")  # kiểm tra mã
    _blobs().delete_prefix(evidence_id)
