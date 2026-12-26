"""Môi trường Alembic: URL lấy từ DATABASE_URL (app.config), migration viết bằng SQL thuần (op.execute)."""
from __future__ import annotations

import sys
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import get_settings  # noqa: E402
from app.schema import sqlalchemy_url  # noqa: E402

config = context.config


def _url() -> str:
    url = config.get_main_option("sqlalchemy.url") or get_settings().database_url
    if not url:
        raise SystemExit("Chưa đặt DATABASE_URL")
    return sqlalchemy_url(url)


def run_migrations_offline() -> None:
    """In SQL ra màn hình (alembic upgrade head --sql) để DBA duyệt trước khi chạy."""
    context.configure(url=_url(), target_metadata=None, literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=None, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
