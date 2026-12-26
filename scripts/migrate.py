"""Chạy migration schema (Alembic) lên DATABASE_URL.

    python scripts/migrate.py              # alembic upgrade head
    python scripts/migrate.py --status     # revision hiện tại / mới nhất
    python scripts/migrate.py --sql        # chỉ in SQL sẽ chạy (để duyệt), không đụng DB

Deploy: chạy lệnh này TRƯỚC khi khởi động phiên bản mới (container "migrate" trong docker-compose.prod.yml), rồi mới chạy
app với DB_SCHEMA_MODE=migrations. Nên backup trước (scripts/backup.py).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--sql", action="store_true")
    args = ap.parse_args()
    from alembic import command

    from app.config import get_settings
    from app.schema import alembic_config, current_revision, head_revision
    url = get_settings().database_url
    if not url:
        raise SystemExit("Chưa đặt DATABASE_URL")
    cfg = alembic_config(url)
    if args.status:
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(url, row_factory=dict_row) as conn:
            print(f"hiện tại: {current_revision(conn) or '(chưa migrate)'} | mới nhất: {head_revision()}")
        return
    command.upgrade(cfg, "head", sql=args.sql)
    if not args.sql:
        print(f"Đã migrate tới {head_revision()}")


if __name__ == "__main__":
    main()
