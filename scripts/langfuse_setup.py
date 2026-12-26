"""Sinh bí mật cho Langfuse self-host (.env.langfuse) và nối cấu hình kết nối vào .env của app.

    python scripts/langfuse_setup.py           # chỉ tạo khi chưa có .env.langfuse
    docker compose -p langfuse --env-file .env.langfuse -f docker-compose.langfuse.yml up -d

- .env.langfuse: mật khẩu Postgres / ClickHouse / Redis / MinIO, khoá mã hoá, API key project và tài khoản đăng nhập
  UI (headless init của Langfuse). File đã nằm trong .gitignore.
- .env: thêm LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_HOST nếu chưa có (chỉ nối thêm, không sửa dòng cũ).
"""
from __future__ import annotations

import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LF_ENV = ROOT / ".env.langfuse"
APP_ENV = ROOT / ".env"


def _env_keys(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {ln.split("=", 1)[0].strip() for ln in path.read_text(encoding="utf-8").splitlines() if "=" in ln and not ln.lstrip().startswith("#")}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    if LF_ENV.exists():
        print(f"Đã có {LF_ENV.name}, giữ nguyên (xoá file và volume Docker nếu muốn tạo lại).")
        values = dict(ln.split("=", 1) for ln in LF_ENV.read_text(encoding="utf-8").splitlines() if "=" in ln and not ln.startswith("#"))
    else:
        values = {
            "LF_POSTGRES_PASSWORD": secrets.token_hex(16),
            "LF_CLICKHOUSE_PASSWORD": secrets.token_hex(16),
            "LF_REDIS_PASSWORD": secrets.token_hex(16),
            "LF_MINIO_PASSWORD": secrets.token_hex(16),
            "LF_SALT": secrets.token_hex(16),
            "LF_ENCRYPTION_KEY": secrets.token_hex(32),
            "LF_NEXTAUTH_SECRET": secrets.token_hex(32),
            "LF_PUBLIC_KEY": "pk-lf-" + secrets.token_hex(16),
            "LF_SECRET_KEY": "sk-lf-" + secrets.token_hex(24),
            "LF_ADMIN_EMAIL": "admin@techzone.local",
            "LF_ADMIN_PASSWORD": secrets.token_urlsafe(12),
        }
        LF_ENV.write_text("# Sinh bởi scripts/langfuse_setup.py - KHÔNG commit\n"
                          + "".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
        print(f"Đã tạo {LF_ENV.name}")

    have = _env_keys(APP_ENV)
    add = {"LANGFUSE_HOST": "http://localhost:3001", "LANGFUSE_PUBLIC_KEY": values["LF_PUBLIC_KEY"],
           "LANGFUSE_SECRET_KEY": values["LF_SECRET_KEY"]}
    missing = {k: v for k, v in add.items() if k not in have}
    if missing:
        with APP_ENV.open("a", encoding="utf-8") as f:
            f.write("\n# Langfuse self-host (scripts/langfuse_setup.py)\n" + "".join(f"{k}={v}\n" for k, v in missing.items()))
        print(f"Đã thêm {', '.join(missing)} vào .env")
    print(f"\nLangfuse UI: http://localhost:3001  đăng nhập {values['LF_ADMIN_EMAIL']} / {values['LF_ADMIN_PASSWORD']}")


if __name__ == "__main__":
    main()
