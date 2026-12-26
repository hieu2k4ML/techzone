"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}
"""
from alembic import op

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = ${repr(branch_labels)}
depends_on = ${repr(depends_on)}


def upgrade() -> None:
    # Viết SQL thuần, an toàn khi chạy lại nếu có thể (IF NOT EXISTS). Cột mới trên bảng lớn: thêm NULL trước, điền dữ liệu, rồi mới đặt NOT NULL.
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
