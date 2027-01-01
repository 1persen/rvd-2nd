"""add deleted_at to audit_logs (SoftDeleteMixin parity)

Revision ID: k6a7b8c9d0e1
Revises: k5f6a7b8c9d0
"""
from alembic import op
import sqlalchemy as sa

revision = "k6a7b8c9d0e1"
down_revision = "k5f6a7b8c9d0"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column(
        "audit_logs",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_audit_logs_deleted_at", "audit_logs", ["deleted_at"])

def downgrade() -> None:
    op.drop_index("ix_audit_logs_deleted_at", table_name="audit_logs")
    op.drop_column("audit_logs", "deleted_at")
