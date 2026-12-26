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


SAFE_HEADERS = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'"}
CONTENT_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


def static_app():
    """Phục vụ /media: chỉ file ảnh, kèm nosniff (trình duyệt không đoán kiểu file) và cache dài (tên file là mã ngẫu nhiên).
    STORAGE_BACKEND=local: file tĩnh trên đĩa; s3: đọc từ bucket (bucket không mở công khai)."""
    from app.blobstore import get_store
    store = get_store("media")
    if store.backend == "local":
        from starlette.staticfiles import StaticFiles

        class MediaFiles(StaticFiles):
            async def get_response(self, path, scope):
                resp = await super().get_response(path, scope)
                resp.headers.update(SAFE_HEADERS)
                if resp.status_code == 200:
                    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
                return resp

        d = get_settings().media_dir
        d.mkdir(parents=True, exist_ok=True)
        return MediaFiles(directory=d)

    from starlette.applications import Starlette
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import Response
    from starlette.routing import Route

    from app.blobstore import BlobNotFound

    async def serve(request):
        path = request.path_params["path"]
        ext = path.rsplit(".", 1)[-1].lower()
        if ext not in CONTENT_TYPES:
            return Response(status_code=404)
        try:
            data = await run_in_threadpool(store.get, path)
        except BlobNotFound:
            return Response(status_code=404)
        return Response(data, media_type=CONTENT_TYPES[ext], headers={**SAFE_HEADERS, "Cache-Control": "public, max-age=31536000, immutable"})

    return Starlette(routes=[Route("/{path:path}", serve)])


def sniff(data: bytes) -> str | None:
    """Đuôi file theo chữ ký nhị phân, hoặc None nếu không phải ảnh được nhận."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _key(sku: str, name: str = "") -> str:
    if not SKU_RE.match(sku):
        raise ImageError("Mã sản phẩm không hợp lệ")
    return f"products/{sku}/{name}" if name else f"products/{sku}"


def save(sku: str, data: bytes) -> str:
    """Lưu ảnh (đĩa hoặc S3, app/blobstore.py), trả về URL tương đối (/media/products/<SKU>/<tên>)."""
    from app.blobstore import get_store
    s = get_settings()
    if not data:
        raise ImageError("File rỗng")
    if len(data) > s.max_image_mb * 1024 * 1024:
        raise ImageError(f"Ảnh tối đa {s.max_image_mb}MB")
    ext = sniff(data)
    if not ext:
        raise ImageError("Chỉ nhận ảnh JPG, PNG hoặc WebP")
    name = f"{secrets.token_hex(8)}.{ext}"
    get_store("media").put(_key(sku, name), data, CONTENT_TYPES[ext])
    return f"{URL_PREFIX}{sku}/{name}"


def owns(sku: str, url: str) -> bool:
    """URL có đúng là ảnh đã tải lên của sản phẩm này không."""
    prefix = f"{URL_PREFIX}{sku}/"
    return url.startswith(prefix) and bool(NAME_RE.match(url[len(prefix):]))


def delete(sku: str, url: str) -> None:
    if not owns(sku, url):
        raise ImageError("Ảnh không thuộc sản phẩm này")
    from app.blobstore import get_store
    get_store("media").delete(_key(sku, url.rsplit("/", 1)[1]))
