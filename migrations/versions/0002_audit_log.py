"""Nhật ký bảo mật tập trung (bảng audit_log): đăng nhập, quản lý nhân viên, thao tác quản trị, lần bị từ chối quyền.

Revision ID: 0002_audit_log
Revises: 0001_baseline
"""
from alembic import op

revision = "0002_audit_log"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.records import record_ddl, split_ddl
    for stmt in split_ddl(record_ddl("audit_log")):
        op.execute(stmt)
    op.execute("CREATE INDEX IF NOT EXISTS audit_log_action_idx ON audit_log ((data->>'action'))")
    op.execute("CREATE INDEX IF NOT EXISTS audit_log_actor_idx ON audit_log ((data->>'actor'))")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS audit_log")
    op.execute("DROP SEQUENCE IF EXISTS audit_log_seq")
