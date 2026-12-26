"""Backup / khôi phục PostgreSQL. KHÔNG xoá gì: backup mới luôn là file mới, khôi phục luôn vào một database MỚI.

    python scripts/backup.py                       # dump DB vào backups/db-<giờ UTC>.dump (định dạng custom của pg_dump)
    python scripts/backup.py --list                # liệt kê bản backup
    python scripts/backup.py --restore backups/db-20261128T100000Z.dump --into support_restore
        # tạo database MỚI "support_restore" rồi nạp bản dump vào; DB đang chạy không bị đụng tới.
        # Kiểm tra xong mới tự đổi DATABASE_URL sang DB mới (hoặc đổi tên DB bằng tay).

Chạy pg_dump / pg_restore bên trong container Postgres (mặc định support-postgres ở máy dev; production: techzone-postgres-1),
nên máy không cần cài PostgreSQL client. Đường dẫn docker: biến DOCKER_BIN, không thì tìm "docker" trong PATH, rồi Docker Desktop.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP_DOCKER = Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "DockerDesktop" / "resources" / "bin" / "docker.exe"


def docker() -> str:
    found = os.getenv("DOCKER_BIN") or shutil.which("docker") or (str(DESKTOP_DOCKER) if DESKTOP_DOCKER.exists() else None)
    if not found:
        sys.exit("Không tìm thấy docker (đặt DOCKER_BIN)")
    return found


def run(args: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run([docker(), *args], check=True, **kw)


def backup(container: str, user: str, db: str, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"db-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.dump"
    part = out.with_suffix(".dump.part")
    with part.open("xb") as f:  # "x": không bao giờ ghi đè file có sẵn
        run(["exec", container, "pg_dump", "-U", user, "-d", db, "-Fc"], stdout=f)
    part.rename(out)
    print(f"Đã backup {db} -> {out} ({out.stat().st_size:,} byte)")
    return out


def restore(container: str, user: str, dump: Path, into: str) -> None:
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", into):
        sys.exit("Tên database mới chỉ gồm chữ thường, số, gạch dưới")
    exists = run(["exec", container, "psql", "-U", user, "-d", "postgres", "-tAc",
                  f"SELECT 1 FROM pg_database WHERE datname = '{into}'"], capture_output=True, text=True).stdout.strip()
    if exists:
        sys.exit(f"Database {into} đã tồn tại: chọn tên khác (script không ghi đè database có sẵn)")
    run(["exec", container, "createdb", "-U", user, into])
    run(["exec", container, "psql", "-U", user, "-d", into, "-qc", "CREATE EXTENSION IF NOT EXISTS vector"])
    with dump.open("rb") as f:
        # --no-owner: nạp được dù user khác user lúc dump. Lỗi lẻ (vd. extension đã có) in ra nhưng vẫn nạp phần còn lại
        r = subprocess.run([docker(), "exec", "-i", container, "pg_restore", "-U", user, "-d", into, "--no-owner"], stdin=f)
    tables = run(["exec", container, "psql", "-U", user, "-d", into, "-tAc",
                  "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"],
                 capture_output=True, text=True).stdout.strip()
    print(f"Đã khôi phục {dump.name} vào database mới {into}: {tables} bảng (pg_restore exit {r.returncode})")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--container", default="support-postgres")
    ap.add_argument("--user", default="support")
    ap.add_argument("--db", default="support")
    ap.add_argument("--dir", type=Path, default=ROOT / "backups")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--restore", type=Path)
    ap.add_argument("--into", help="tên database MỚI để khôi phục vào")
    a = ap.parse_args()
    if a.list:
        for p in sorted(a.dir.glob("**/db-*.dump")):
            print(f"{p.relative_to(a.dir)}  {p.stat().st_size:,} byte")
    elif a.restore:
        if not a.into:
            sys.exit("Cần --into <tên database mới>")
        restore(a.container, a.user, a.restore, a.into)
    else:
        backup(a.container, a.user, a.db, a.dir)


if __name__ == "__main__":
    main()
