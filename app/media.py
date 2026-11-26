"""Ảnh sản phẩm tải lên từ dashboard: lưu file ở MEDIA_DIR/products/<SKU>/<mã ngẫu nhiên>.<đuôi>, phục vụ tại /media/...

An toàn:
- Chỉ nhận JPEG / PNG / WebP, nhận dạng bằng chữ ký đầu file (không tin Content-Type hay tên file của trình duyệt).
  Không nhận SVG / HTML vì có thể chứa script khi mở trực tiếp.
- Tên file do server sinh, không dùng tên người dùng gửi lên (không đi ra ngoài thư mục được).
- Giới hạn dung lượng (MAX_IMAGE_MB), tối đa MAX_IMAGES ảnh mỗi sản phẩm.
"""
from __future__ import annotations

import re
import secrets
from pathlib import Path

from app.config import get_settings

MAX_IMAGES = 8
URL_PREFIX = "/media/products/"
SKU_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,39}$")
NAME_RE = re.compile(r"^[a-f0-9]{16}\.(jpg|png|webp)$")


class ImageError(ValueError):
    pass


def static_app():
    """Phục vụ /media: chỉ file tĩnh, kèm nosniff (trình duyệt không đoán kiểu file) và cache dài (tên file là mã ngẫu nhiên)."""
    from starlette.staticfiles import StaticFiles

    class MediaFiles(StaticFiles):
        async def get_response(self, path, scope):
            resp = await super().get_response(path, scope)
            resp.headers["X-Content-Type-Options"] = "nosniff"
            resp.headers["Content-Security-Policy"] = "default-src 'none'"
            if resp.status_code == 200:
                resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return resp

    d = get_settings().media_dir
    d.mkdir(parents=True, exist_ok=True)
    return MediaFiles(directory=d)


def sniff(data: bytes) -> str | None:
    """Đuôi file theo chữ ký nhị phân, hoặc None nếu không phải ảnh được nhận."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _dir(sku: str) -> Path:
    if not SKU_RE.match(sku):
        raise ImageError("Mã sản phẩm không hợp lệ")
    return get_settings().media_dir / "products" / sku


def save(sku: str, data: bytes) -> str:
    """Lưu ảnh, trả về URL tương đối (/media/products/<SKU>/<tên>)."""
    s = get_settings()
    if not data:
        raise ImageError("File rỗng")
    if len(data) > s.max_image_mb * 1024 * 1024:
        raise ImageError(f"Ảnh tối đa {s.max_image_mb}MB")
    ext = sniff(data)
    if not ext:
        raise ImageError("Chỉ nhận ảnh JPG, PNG hoặc WebP")
    folder = _dir(sku)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(8)}.{ext}"
    (folder / name).write_bytes(data)
    return f"{URL_PREFIX}{sku}/{name}"


def owns(sku: str, url: str) -> bool:
    """URL có đúng là ảnh đã tải lên của sản phẩm này không."""
    prefix = f"{URL_PREFIX}{sku}/"
    return url.startswith(prefix) and bool(NAME_RE.match(url[len(prefix):]))


def delete(sku: str, url: str) -> None:
    if not owns(sku, url):
        raise ImageError("Ảnh không thuộc sản phẩm này")
    (_dir(sku) / url.rsplit("/", 1)[1]).unlink(missing_ok=True)
