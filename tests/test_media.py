"""Ảnh sản phẩm: tải lên (chỉ ảnh thật, chỉ admin), phục vụ tại /media, đổi thứ tự / xoá."""
import struct
import zlib

import pytest
from fastapi.testclient import TestClient

from app.auth import current_staff
from app.main import app
from tests.test_checkout import mk_product

client = TestClient(app)


def png(w: int = 2, h: int = 2) -> bytes:
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * w for _ in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def upload(sku: str, data: bytes, ctype: str = "image/png"):
    return client.post(f"/admin/products/{sku}/images", content=data, headers={"Content-Type": ctype})


def test_upload_serve_reorder_delete():
    sku = mk_product()
    r = upload(sku, png())
    assert r.status_code == 201, r.text
    first = r.json()["images"][0]
    assert first.startswith(f"/media/products/{sku}/") and first.endswith(".png")
    jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 100
    second = upload(sku, jpg, "image/jpeg").json()["images"][1]
    # Ảnh hiện ở cửa hàng và phục vụ được, kèm nosniff
    assert client.get(f"/shop/products/{sku}").json()["images"] == [first, second]
    f = client.get(first)
    assert f.status_code == 200 and f.content == png() and f.headers["x-content-type-options"] == "nosniff"
    # Đổi ảnh đại diện, rồi bỏ một ảnh (file bị xoá)
    assert client.patch(f"/admin/products/{sku}", json={"images": [second, first]}).json()["images"] == [second, first]
    assert client.patch(f"/admin/products/{sku}", json={"images": [second]}).json()["images"] == [second]
    assert client.get(first).status_code == 404
    # Không chèn được URL ngoài vào danh sách ảnh
    r = client.patch(f"/admin/products/{sku}", json={"images": [second, "https://evil.example/x.png"]})
    assert r.status_code == 422


@pytest.mark.parametrize("data,ctype", [
    (b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "image/svg+xml"),
    (b"<html><script>alert(1)</script></html>", "image/png"),  # khai báo sai kiểu: vẫn bị chặn theo nội dung
    (b"", "image/png"),
])
def test_rejects_non_images(data, ctype):
    sku = mk_product()
    assert upload(sku, data, ctype).status_code in (415, 422)
    assert client.get(f"/shop/products/{sku}").json()["images"] == []


def test_size_and_count_limits(monkeypatch):
    from app.config import get_settings
    sku = mk_product()
    monkeypatch.setattr(get_settings(), "max_image_mb", 0)
    assert upload(sku, png()).status_code == 413
    monkeypatch.undo()
    for _ in range(8):
        assert upload(sku, png()).status_code == 201
    assert upload(sku, png()).status_code == 409
    assert upload("KHONG-CO", png()).status_code == 404


def test_only_admin_uploads():
    sku = mk_product()
    app.dependency_overrides[current_staff] = lambda: {"username": "nv1", "name": "NV", "role": "agent", "active": True}
    try:
        assert upload(sku, png()).status_code == 403
        assert client.patch(f"/admin/products/{sku}", json={"images": []}).status_code == 403
    finally:
        app.dependency_overrides.pop(current_staff, None)
