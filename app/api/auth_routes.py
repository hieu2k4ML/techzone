"""Đăng nhập / đăng ký nhân viên."""
from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app.api.public import client_ip
from app.auth import LoginRefused, authenticate, create_token, current_staff, hash_password, verify_password
from app.config import get_settings
from app.persistence import get_persistence
from app.ratelimit import get_limiter
from app.schemas import AdminRegister, LoginIn, LoginOut, PasswordChange, StaffOut, StaffRegister

router = APIRouter(prefix="/auth", tags=["đăng nhập"])


@router.post("/login", response_model=LoginOut)
async def login(body: LoginIn, request: Request):
    d = await get_limiter().hit(f"login:{client_ip(request)}", get_settings().rate_limit_login_per_5min, 300)
    if not d.allowed:
        raise HTTPException(429, f"Đăng nhập sai quá nhiều lần, thử lại sau {d.retry_after} giây", headers={"Retry-After": str(d.retry_after)})
    try:
        staff = await run_in_threadpool(authenticate, get_persistence().staff, body.username, body.password)
    except LoginRefused as e:
        raise HTTPException(403, str(e)) from None
    if not staff:
        raise HTTPException(401, "Sai tên đăng nhập hoặc mật khẩu")
    if body.portal == "admin" and staff["role"] != "admin":
        raise HTTPException(403, "Tài khoản này không có quyền quản trị. Dùng trang đăng nhập nhân viên.")
    token, exp = create_token(staff)
    return LoginOut(access_token=token, expires_at=exp, staff=staff)


@router.post("/register", response_model=StaffOut, status_code=201)
async def register(body: StaffRegister, request: Request):
    """Nhân viên mới tự đăng ký. Tài khoản chờ quản trị viên duyệt (tab Nhân viên) mới đăng nhập được."""
    s = get_settings()
    if not s.allow_staff_registration:
        raise HTTPException(403, "Đăng ký đang tắt, liên hệ quản trị viên để được cấp tài khoản")
    d = await get_limiter().hit(f"register:{client_ip(request)}", s.rate_limit_register_per_hour, 3600)
    if not d.allowed:
        raise HTTPException(429, f"Đăng ký quá nhiều lần, thử lại sau {d.retry_after // 60 + 1} phút", headers={"Retry-After": str(d.retry_after)})
    try:
        return await run_in_threadpool(get_persistence().staff.create, body.username, body.name.strip(), "agent",
                                       hash_password(body.password), True)
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@router.post("/admin/register", response_model=StaffOut, status_code=201)
async def register_admin(body: AdminRegister, request: Request):
    """Đăng ký tài khoản quản trị bằng mã mời (ADMIN_INVITE_CODE). Không có mã mời thì không ai tự tạo được admin."""
    s = get_settings()
    d = await get_limiter().hit(f"register:{client_ip(request)}", s.rate_limit_register_per_hour, 3600)
    if not d.allowed:
        raise HTTPException(429, f"Đăng ký quá nhiều lần, thử lại sau {d.retry_after // 60 + 1} phút", headers={"Retry-After": str(d.retry_after)})
    if not s.admin_invite_code:
        raise HTTPException(403, "Đăng ký quản trị đang tắt. Nhờ quản trị viên hiện tại cấp quyền trong tab Nhân viên.")
    if not hmac.compare_digest(body.invite_code.strip().encode(), s.admin_invite_code.encode()):
        raise HTTPException(403, "Mã mời không đúng")
    try:
        return await run_in_threadpool(get_persistence().staff.create, body.username, body.name.strip(), "admin",
                                       hash_password(body.password), False)
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@router.get("/me", response_model=StaffOut)
def me(staff: dict = Depends(current_staff)):
    return staff


@router.post("/password", status_code=204)
async def change_password(body: PasswordChange, staff: dict = Depends(current_staff)):
    repo = get_persistence().staff
    row = await run_in_threadpool(repo.get_by_username, staff["username"])
    if not row or not await run_in_threadpool(verify_password, body.old_password, row["password_hash"]):
        raise HTTPException(400, "Mật khẩu hiện tại không đúng")
    await run_in_threadpool(repo.update, staff["username"], {"password_hash": hash_password(body.new_password)})
