"""Tài khoản nhân viên và đăng nhập.

- Mật khẩu băm bằng scrypt (thư viện chuẩn), so sánh hằng thời gian.
- Đăng nhập trả JWT (HS256, ký bằng JWT_SECRET), sống JWT_TTL_HOURS giờ. Mọi /admin/* yêu cầu header
  `Authorization: Bearer <token>`.
- Hai vai trò: `admin` (quản lý tài khoản nhân viên + mọi việc) và `agent` (xử lý phiếu, hoàn tiền, trả lời khách).
- Khởi động lần đầu (chưa có nhân viên nào): tạo tài khoản admin từ ADMIN_USERNAME / ADMIN_PASSWORD.
- Nhân viên mới tự đăng ký ở /register: tài khoản ở trạng thái CHỜ DUYỆT (pending), chưa đăng nhập được cho tới khi
  quản trị viên duyệt. Không tự cấp quyền: ai biết địa chỉ trang cũng không tự vào xem hội thoại/duyệt hoàn tiền được.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import threading
from datetime import datetime, timedelta, timezone
from typing import Literal, Protocol

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import get_settings

log = logging.getLogger(__name__)
Role = Literal["admin", "agent"]
ROLES = ("admin", "agent")


# ------------------------------------------------------------------ mật khẩu
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = 2**14, 8, 1
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, digest = stored.split("$")
        if algo != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(got, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


# Băm sẵn một mật khẩu giả: khi username không tồn tại vẫn tốn thời gian như khi sai mật khẩu (không lộ username nào có thật)
_DUMMY_HASH = hash_password("dummy-password-for-timing")


# ------------------------------------------------------------------ kho tài khoản
def _public(row: dict | None) -> dict | None:
    if not row:
        return None
    return {k: v for k, v in row.items() if k != "password_hash"}


class StaffRepo(Protocol):
    def get_by_username(self, username: str) -> dict | None: ...
    def list(self) -> list[dict]: ...
    def create(self, username: str, name: str, role: str, password_hash: str, pending: bool = False) -> dict: ...
    def update(self, username: str, changes: dict) -> dict | None: ...
    def delete_pending(self, username: str) -> bool: ...
    def count(self) -> int: ...


class MemoryStaffRepo:
    def __init__(self) -> None:
        self._rows: dict[str, dict] = {}
        self._lock = threading.Lock()

    def get_by_username(self, username):
        r = self._rows.get(username.lower())
        return dict(r) if r else None

    def list(self):
        return [_public(r) for r in sorted(self._rows.values(), key=lambda r: r["created_at"])]

    def create(self, username, name, role, password_hash, pending=False):
        with self._lock:
            key = username.lower()
            if key in self._rows:
                raise ValueError("Tên đăng nhập đã tồn tại")
            row = {"username": key, "name": name, "role": role, "active": not pending, "pending": pending,
                   "password_hash": password_hash, "created_at": datetime.now(timezone.utc)}
            self._rows[key] = row
            return _public(row)

    def update(self, username, changes):
        with self._lock:
            r = self._rows.get(username.lower())
            if not r:
                return None
            r.update(changes)
            return _public(r)

    def delete_pending(self, username):
        with self._lock:
            r = self._rows.get(username.lower())
            if not r or not r.get("pending"):
                return False
            del self._rows[username.lower()]
            return True

    def count(self):
        return len(self._rows)


class PostgresStaffRepo:
    DDL = """
    CREATE TABLE IF NOT EXISTS staff (
        username       TEXT PRIMARY KEY,
        name           TEXT NOT NULL,
        role           TEXT NOT NULL CHECK (role IN ('admin', 'agent')),
        active         BOOLEAN NOT NULL DEFAULT TRUE,
        password_hash  TEXT NOT NULL,
        created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    ALTER TABLE staff ADD COLUMN IF NOT EXISTS pending BOOLEAN NOT NULL DEFAULT FALSE
    """

    def __init__(self, pool) -> None:
        from app.records import run_ddl
        self.pool = pool
        with pool.connection() as conn:
            run_ddl(conn, self.DDL)

    def get_by_username(self, username):
        with self.pool.connection() as conn:
            return conn.execute("SELECT * FROM staff WHERE username = %s", (username.lower(),)).fetchone()

    def list(self):
        with self.pool.connection() as conn:
            return [_public(r) for r in conn.execute("SELECT * FROM staff ORDER BY created_at").fetchall()]

    def create(self, username, name, role, password_hash, pending=False):
        from psycopg.errors import UniqueViolation
        try:
            with self.pool.connection() as conn:
                row = conn.execute("INSERT INTO staff (username, name, role, password_hash, active, pending) "
                                   "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
                                   (username.lower(), name, role, password_hash, not pending, pending)).fetchone()
        except UniqueViolation:
            raise ValueError("Tên đăng nhập đã tồn tại") from None
        return _public(row)

    def update(self, username, changes):
        allowed = {k: v for k, v in changes.items() if k in ("name", "role", "active", "pending", "password_hash")}
        if not allowed:
            return _public(self.get_by_username(username))
        sets = ", ".join(f"{k} = %s" for k in allowed)
        with self.pool.connection() as conn:
            row = conn.execute(f"UPDATE staff SET {sets} WHERE username = %s RETURNING *",
                               (*allowed.values(), username.lower())).fetchone()
        return _public(row)

    def delete_pending(self, username):
        with self.pool.connection() as conn:
            return conn.execute("DELETE FROM staff WHERE username = %s AND pending RETURNING username",
                                (username.lower(),)).fetchone() is not None

    def count(self):
        with self.pool.connection() as conn:
            return conn.execute("SELECT count(*) AS n FROM staff").fetchone()["n"]


def ensure_bootstrap_admin(repo: StaffRepo) -> None:
    """Chưa có nhân viên nào thì tạo admin từ .env, để có người đăng nhập vào quản lý các tài khoản khác."""
    if repo.count() > 0:
        return
    s = get_settings()
    password = s.admin_password
    if not password:
        password = secrets.token_urlsafe(12)
        log.warning("Chưa đặt ADMIN_PASSWORD. Tạo tài khoản admin '%s' với mật khẩu tạm: %s  (đổi ngay sau khi đăng nhập)",
                    s.admin_username, password)
    repo.create(s.admin_username, "Quản trị viên", "admin", hash_password(password))
    log.info("Đã tạo tài khoản admin '%s'", s.admin_username)


# ------------------------------------------------------------------ JWT
_ephemeral_secret = secrets.token_urlsafe(48)


def _secret() -> str:
    s = get_settings().jwt_secret
    if not s:
        return _ephemeral_secret  # chưa đặt JWT_SECRET: token mất hiệu lực khi khởi động lại (cảnh báo lúc khởi động)
    return s


def create_token(staff: dict) -> tuple[str, datetime]:
    exp = datetime.now(timezone.utc) + timedelta(hours=get_settings().jwt_ttl_hours)
    token = jwt.encode({"sub": staff["username"], "role": staff["role"], "typ": "staff", "exp": exp}, _secret(), algorithm="HS256")
    return token, exp


def create_customer_token(customer: dict) -> tuple[str, datetime]:
    """Token của khách hàng: typ=customer, không dùng được cho /admin."""
    exp = datetime.now(timezone.utc) + timedelta(hours=get_settings().customer_jwt_ttl_hours)
    token = jwt.encode({"sub": customer["customer_id"], "typ": "customer", "exp": exp}, _secret(), algorithm="HS256")
    return token, exp


def _decode(token: str) -> dict:
    try:
        return jwt.decode(token, _secret(), algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Phiên đăng nhập đã hết hạn", headers={"WWW-Authenticate": "Bearer"}) from None
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Token không hợp lệ", headers={"WWW-Authenticate": "Bearer"}) from None


class LoginRefused(Exception):
    """Đúng mật khẩu nhưng chưa được vào: chờ duyệt hoặc bị khoá (chỉ nói lý do khi mật khẩu đúng, không lộ username nào tồn tại)."""


def authenticate(repo: StaffRepo, username: str, password: str) -> dict | None:
    row = repo.get_by_username(username)
    if not row:
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, row["password_hash"]):
        return None
    if row.get("pending"):
        raise LoginRefused("Tài khoản đang chờ quản trị viên duyệt")
    if not row["active"]:
        raise LoginRefused("Tài khoản đã bị khoá, liên hệ quản trị viên")
    return _public(row)


_bearer = HTTPBearer(auto_error=False)


def _staff_repo() -> StaffRepo:
    from app.persistence import get_persistence
    return get_persistence().staff


def current_staff(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict:
    if not creds:
        raise HTTPException(401, "Cần đăng nhập", headers={"WWW-Authenticate": "Bearer"})
    payload = _decode(creds.credentials)
    if payload.get("typ", "staff") != "staff":  # token khách hàng không vào được dashboard
        raise HTTPException(401, "Cần đăng nhập tài khoản nhân viên", headers={"WWW-Authenticate": "Bearer"})
    staff = _public(_staff_repo().get_by_username(payload["sub"]))
    if not staff or not staff["active"]:  # tài khoản bị khoá thì token cũ cũng mất hiệu lực ngay
        raise HTTPException(401, "Tài khoản không còn hoạt động", headers={"WWW-Authenticate": "Bearer"})
    return staff


def actor_of(authorization: str | None) -> str:
    """Nhãn người gọi cho nhật ký ("staff:<tên>", "customer:<mã>", "anonymous", "invalid_token"). Không tra DB, không ném lỗi."""
    if not authorization or not authorization.lower().startswith("bearer "):
        return "anonymous"
    try:
        p = _decode(authorization.split(" ", 1)[1])
    except Exception:
        return "invalid_token"
    return f"{p.get('typ', 'staff')}:{p.get('sub')}"


def require_admin(staff: dict = Depends(current_staff)) -> dict:
    if staff["role"] != "admin":
        raise HTTPException(403, "Chỉ quản trị viên được làm việc này")
    return staff


# ------------------------------------------------------------------ khách hàng
def _customer_repo():
    from app.persistence import get_persistence
    return get_persistence().customers


def _customer_from(creds: HTTPAuthorizationCredentials) -> dict:
    payload = _decode(creds.credentials)
    if payload.get("typ") != "customer":
        raise HTTPException(401, "Cần đăng nhập tài khoản khách hàng", headers={"WWW-Authenticate": "Bearer"})
    cust = _customer_repo().get(payload["sub"])
    if not cust:
        raise HTTPException(401, "Tài khoản không còn tồn tại", headers={"WWW-Authenticate": "Bearer"})
    return {k: v for k, v in cust.items() if k != "password_hash"}


def current_customer(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict:
    if not creds:
        raise HTTPException(401, "Cần đăng nhập", headers={"WWW-Authenticate": "Bearer"})
    return _customer_from(creds)


def authenticate_customer(login: str, password: str) -> dict | None:
    """Đăng nhập bằng số điện thoại hoặc email."""
    from app.data_store import normalize_phone
    repo = _customer_repo()
    login = login.strip()
    row = repo.by_email(login) if "@" in login else repo.by_phone(normalize_phone(login))
    if not row:
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, row["password_hash"]):
        return None
    return {k: v for k, v in row.items() if k != "password_hash"}
