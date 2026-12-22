"""add webhook retry columns to webhook_logs

Revision ID: b9e4f7a2c3d1
Revises: 661276b32b21
Create Date: 2026-12-16 03:05:00.000000

Additive migration for the admin "Retry Aman" webhook feature (F1-3):
- retry_count: how many times an admin replayed this callback
- next_retry_at: backoff timestamp after a failed replay
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b9e4f7a2c3d1'
down_revision: Union[str, None] = '661276b32b21'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'webhook_logs',
        sa.Column('retry_count', sa.Integer(), nullable=False, server_default='0'),
    )
    op.add_column(
        'webhook_logs',
        sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=True),
    )
    # Existing rows are backfilled by server_default; drop the default so the
    # model default (Python-side) stays the single source of truth going forward.
    op.alter_column('webhook_logs', 'retry_count', server_default=None)


def downgrade() -> None:
    op.drop_column('webhook_logs', 'next_retry_at')
    op.drop_column('webhook_logs', 'retry_count')
