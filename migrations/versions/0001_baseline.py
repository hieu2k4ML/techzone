"""Baseline: toàn bộ schema hiện có của ứng dụng (hội thoại, nhân viên, thống kê, khách, đơn, sản phẩm, phiếu / hoàn tiền /
ca / cảnh báo / bằng chứng..., thanh toán, kết quả đánh giá, RAG pgvector, semantic cache).

Lấy DDL từ app/schema.py (cùng nguồn với repo). Mọi câu IF NOT EXISTS: chạy trên DB đang có dữ liệu chỉ tạo phần còn thiếu.

Revision ID: 0001_baseline
Revises:
"""
from alembic import op

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.schema import baseline_statements
    for stmt in baseline_statements():
        op.execute(stmt)


def downgrade() -> None:
    raise RuntimeError("Không hạ cấp baseline: sẽ xoá toàn bộ dữ liệu. Khôi phục từ bản backup (scripts/backup.py) nếu cần.")
