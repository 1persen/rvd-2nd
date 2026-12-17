"""add supporters annotation table

Revision ID: j4e5f6a7b8c9
Revises: c2f5a8d1e4b7
Create Date: 2026-12-16 08:00:00.000000

F2-1: tabel anotasi admin per pendukung. Identitas pendukung turunan dari
payments (event_id + supporter_phone); tabel ini hanya menyimpan tag
(vip/blocked) dan catatan per (event_id, phone) — tanpa baris di sini
pendukung tetap muncul di list admin tanpa anotasi.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'j4e5f6a7b8c9'
down_revision: Union[str, None] = 'c2f5a8d1e4b7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'supporters',
        sa.Column('id', sa.String(40), primary_key=True),
        sa.Column(
            'event_id',
            sa.String(40),
            sa.ForeignKey('events.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('phone', sa.String(20), nullable=False),
        sa.Column('tag', sa.String(20), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('event_id', 'phone', name='uq_supporters_event_phone'),
    )
    op.create_index('ix_supporters_event_id', 'supporters', ['event_id'])
    op.create_index('ix_supporters_tag', 'supporters', ['tag'])


def downgrade() -> None:
    op.drop_index('ix_supporters_tag', table_name='supporters')
    op.drop_index('ix_supporters_event_id', table_name='supporters')
    op.drop_table('supporters')
