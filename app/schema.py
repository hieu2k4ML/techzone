"""Schema PostgreSQL của ứng dụng, quản lý bằng Alembic (migrations/).

- `baseline_statements()`: toàn bộ DDL hiện có (lấy từ đúng các hằng / hàm mà repo dùng), theo thứ tự phụ thuộc
  (customers trước orders...). Revision 0001_baseline chạy danh sách này; mọi câu đều IF NOT EXISTS nên áp được lên DB đang
  chạy mà không mất dữ liệu.
- Thay đổi schema về sau: thêm revision mới trong migrations/versions/ (xem README), KHÔNG sửa baseline.
- DB_SCHEMA_MODE=migrations: repo không tự chạy DDL (app/records.run_ddl); server kiểm tra DB đã ở revision mới nhất lúc
  khởi động (`check_current`) và dừng với hướng dẫn nếu chưa. Mặc định "auto" giữ cách cũ cho máy dev / test.
- Bảng checkpoint của LangGraph (checkpoints, checkpoint_*) do LangGraph tự quản lý migration (PostgresSaver.setup()).
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def baseline_statements(embedding_dim: int | None = None) -> list[str]:
    from app.analytics import PostgresAnalyticsRepo
    from app.auth import PostgresStaffRepo
    from app.config import get_settings
    from app.customers import PostgresCustomerRepo, PostgresOrderRepo
    from app.payments.repo import PostgresPaymentRepo
    from app.persistence import CONVERSATIONS_DDL
    from app.products import PostgresProductRepo
    from app.rag.retriever import rag_ddl
    from app.records import BASELINE_KINDS as KINDS
    from app.records import record_ddl, split_ddl
    from app.semantic_cache import cache_ddl
    from evals.e2e.store import DDL as EVAL_DDL

    dim = embedding_dim or get_settings().embedding_dim
    blocks = [CONVERSATIONS_DDL, PostgresStaffRepo.DDL, PostgresAnalyticsRepo.DDL, PostgresCustomerRepo.DDL,
              PostgresOrderRepo.DDL, PostgresProductRepo.DDL, *(record_ddl(k) for k in KINDS), PostgresPaymentRepo.DDL,
              EVAL_DDL, rag_ddl(dim), cache_ddl(dim)]
    return [stmt for block in blocks for stmt in split_ddl(block)]


def alembic_config(url: str | None = None):
    from alembic.config import Config
    from app.config import get_settings
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlalchemy_url(url or get_settings().database_url))
    return cfg


def sqlalchemy_url(url: str) -> str:
    """postgresql://... -> postgresql+psycopg://... (driver psycopg 3 đã có sẵn)."""
    return url.replace("postgresql://", "postgresql+psycopg://", 1) if url.startswith("postgresql://") else url


def head_revision() -> str:
    from alembic.script import ScriptDirectory
    return ScriptDirectory.from_config(alembic_config("postgresql://x/y")).get_current_head()


def current_revision(conn) -> str | None:
    """Revision hiện tại của DB (bảng alembic_version), None nếu chưa từng chạy migration."""
    exists = conn.execute("SELECT to_regclass('public.alembic_version') AS t").fetchone()
    if not (exists and (exists["t"] if isinstance(exists, dict) else exists[0])):
        return None
    row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    return (row["version_num"] if isinstance(row, dict) else row[0]) if row else None


def check_current(pool) -> None:
    """DB_SCHEMA_MODE=migrations: DB phải ở revision mới nhất, nếu không server dừng (tránh chạy code mới trên schema cũ)."""
    head = head_revision()
    with pool.connection() as conn:
        cur = current_revision(conn)
    if cur != head:
        raise RuntimeError(f"Schema DB đang ở revision {cur or '(chưa migrate)'}, code cần {head}. "
                           "Chạy: python -m alembic upgrade head  (hoặc python scripts/migrate.py)")
