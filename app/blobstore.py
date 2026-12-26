"""Lưu file nhị phân (ảnh sản phẩm, ảnh / video bằng chứng): ổ đĩa cục bộ hoặc object storage S3-compatible (MinIO, AWS S3...).

    STORAGE_BACKEND=local   -> MEDIA_DIR / EVIDENCE_DIR trên máy (mặc định, chạy 1 máy)
    STORAGE_BACKEND=s3      -> bucket S3_BUCKET, khoá "media/..." và "evidence/..." (nhiều worker / nhiều máy dùng chung)

Hai "kho" logic: `get_store("media")` (ảnh sản phẩm, phục vụ công khai) và `get_store("evidence")` (bằng chứng của khách,
RIÊNG TƯ: chỉ đọc qua API có kiểm tra quyền / link ký). Bucket không mở công khai: mọi lượt tải đi qua backend.
Khoá (key) luôn do server sinh; vẫn chặn "..", "\\" và đường dẫn tuyệt đối để không đi ra ngoài thư mục / prefix.
"""
from __future__ import annotations

import io
import re
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from app.config import get_settings

_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*(/[A-Za-z0-9][A-Za-z0-9_.-]*)*$")


class BlobNotFound(KeyError):
    pass


def check_key(key: str) -> str:
    if not key or len(key) > 300 or ".." in key or not _KEY.match(key):
        raise BlobNotFound(key)
    return key


class BlobStore(Protocol):
    backend: str

    def put(self, key: str, data: bytes, content_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...
    def delete_prefix(self, prefix: str) -> None: ...
    def local_path(self, key: str) -> Path | None: ...


class LocalBlobStore:
    backend = "local"

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        p = (self.root / check_key(key)).resolve()
        if self.root.resolve() not in p.parents:
            raise BlobNotFound(key)
        return p

    def put(self, key, data, content_type):
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def get(self, key):
        p = self._path(key)
        if not p.is_file():
            raise BlobNotFound(key)
        return p.read_bytes()

    def exists(self, key):
        try:
            return self._path(key).is_file()
        except BlobNotFound:
            return False

    def delete(self, key):
        self._path(key).unlink(missing_ok=True)

    def delete_prefix(self, prefix):
        import shutil
        d = self._path(prefix.rstrip("/"))
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)

    def local_path(self, key):
        p = self._path(key)
        return p if p.is_file() else None


class S3BlobStore:
    backend = "s3"

    def __init__(self, prefix: str) -> None:
        from minio import Minio
        s = get_settings()
        self.bucket, self.prefix = s.s3_bucket, prefix.rstrip("/") + "/"
        self.client = Minio(s.s3_endpoint, access_key=s.s3_access_key, secret_key=s.s3_secret_key, secure=s.s3_secure,
                            region=s.s3_region or None)
        if not self.client.bucket_exists(self.bucket):
            self.client.make_bucket(self.bucket)

    def _k(self, key: str) -> str:
        return self.prefix + check_key(key)

    def put(self, key, data, content_type):
        self.client.put_object(self.bucket, self._k(key), io.BytesIO(data), len(data), content_type=content_type)

    def get(self, key):
        from minio.error import S3Error
        try:
            resp = self.client.get_object(self.bucket, self._k(key))
        except S3Error as e:
            if e.code in ("NoSuchKey", "NoSuchObject"):
                raise BlobNotFound(key) from None
            raise
        try:
            return resp.read()
        finally:
            resp.close()
            resp.release_conn()

    def exists(self, key):
        from minio.error import S3Error
        try:
            self.client.stat_object(self.bucket, self._k(key))
            return True
        except (S3Error, BlobNotFound):
            return False

    def delete(self, key):
        self.client.remove_object(self.bucket, self._k(key))

    def delete_prefix(self, prefix):
        from minio.deleteobjects import DeleteObject
        objs = self.client.list_objects(self.bucket, prefix=self._k(prefix.rstrip("/")) + "/", recursive=True)
        errors = self.client.remove_objects(self.bucket, (DeleteObject(o.object_name) for o in objs))
        for _ in errors:  # remove_objects chạy lười: phải duyệt kết quả thì mới xoá
            pass

    def local_path(self, key):
        return None


@lru_cache
def get_store(kind: str) -> BlobStore:
    """kind: "media" (ảnh sản phẩm) | "evidence" (bằng chứng của khách)."""
    s = get_settings()
    if s.storage_backend.lower() == "s3":
        return S3BlobStore(kind)
    return LocalBlobStore(s.media_dir if kind == "media" else s.evidence_dir)
