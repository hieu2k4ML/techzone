"""Đối soát thanh toán: cột truy vấn cổng ở bảng payments (gateway_created cho VNPay querydr, checked_at / check_count /
check_state) và kho báo cáo đối soát theo ngày (payment_reconciliations).

Revision ID: 0003_payment_reconcile
Revises: 0002_audit_log
"""
from alembic import op

revision = "0003_payment_reconcile"
down_revision = "0002_audit_log"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.payments.repo import PostgresPaymentRepo
    from app.records import record_ddl, split_ddl
    for stmt in split_ddl(PostgresPaymentRepo.DDL_RECONCILE) + split_ddl(record_ddl("payment_reconciliations")):
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS payment_reconciliations")
    op.execute("DROP SEQUENCE IF EXISTS payment_reconciliations_seq")
    op.execute("DROP INDEX IF EXISTS payments_pending_idx")
    op.execute("DROP INDEX IF EXISTS payments_created_idx")
    for col in ("check_state", "check_count", "checked_at", "gateway_created"):
        op.execute(f"ALTER TABLE payments DROP COLUMN IF EXISTS {col}")
