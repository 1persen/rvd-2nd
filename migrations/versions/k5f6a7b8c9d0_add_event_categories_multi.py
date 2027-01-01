"""add event categories (multi-category selection)

Revision ID: k5f6a7b8c9d0
Revises: j4e5f6a7b8c9
"""
from alembic import op
import sqlalchemy as sa

revision = "k5f6a7b8c9d0"
down_revision = "j4e5f6a7b8c9"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column("events", sa.Column("categories", sa.JSON(), nullable=True))

def downgrade() -> None:
    op.drop_column("events", "categories")
