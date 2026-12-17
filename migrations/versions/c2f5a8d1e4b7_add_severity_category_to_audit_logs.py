"""add severity and category to audit_logs

Revision ID: c2f5a8d1e4b7
Revises: b9e4f7a2c3d1
Create Date: 2026-12-16 04:00:00.000000

F1-4: derived classification columns for the audit trail.
- severity: info | warning | critical (indexed)
- category: auth | payment | data | system (indexed)

Existing rows are backfilled in-statement from the same rules as
app.repositories.audit_log.classify() (BACKFILL_SQL below is kept in sync with
classify() and is imported by tests/test_admin_severity.py to verify it).
After the backfill the server defaults are dropped so the Python-side
classification is the single source of truth going forward (same pattern as
b9e4f7a2c3d1_add_webhook_retry_columns).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c2f5a8d1e4b7'
down_revision: Union[str, None] = 'b9e4f7a2c3d1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Backfill mirrors classify() in app/repositories/audit_log.py:
# 1. middleware rows ("{METHOD} /api/v1/...") — severity from detail.status_code,
#    category from the path segment after /api/v1 (auth→auth, payments→payment,
#    else data);
# 2. curated actions — explicit (severity, category) pairs;
# 3. everything else — the neutral bucket (info, system).
BACKFILL_SQL = """
UPDATE audit_logs
SET severity = CASE
        WHEN action ~ '^[A-Z]+ /api/v1/' THEN
            CASE
                WHEN COALESCE((detail->>'status_code')::int, 0) >= 500 THEN 'critical'
                WHEN COALESCE((detail->>'status_code')::int, 0) >= 400 THEN 'warning'
                ELSE 'info'
            END
        WHEN action IN ('payment.manual_resolve', 'payment.refund.uncertain')
            THEN 'critical'
        WHEN action IN (
            'user.create', 'event.delete', 'team.delete', 'team.import',
            'payment.refund.success', 'payment.refund.rejected', 'webhook.retry'
        ) THEN 'warning'
        ELSE 'info'
    END,
    category = CASE
        WHEN action IN ('admin.login', 'user.create') THEN 'auth'
        WHEN action LIKE 'payment.%'
            OR action IN ('vote.created', 'webhook.retry') THEN 'payment'
        WHEN action LIKE 'event.%' OR action LIKE 'team.%' THEN 'data'
        WHEN action ~ '^[A-Z]+ /api/v1/auth/' THEN 'auth'
        WHEN action ~ '^[A-Z]+ /api/v1/payments/' THEN 'payment'
        WHEN action ~ '^[A-Z]+ /api/v1/' THEN 'data'
        ELSE 'system'
    END
"""


def upgrade() -> None:
    op.add_column(
        'audit_logs',
        sa.Column('severity', sa.String(20), nullable=False, server_default='info'),
    )
    op.add_column(
        'audit_logs',
        sa.Column('category', sa.String(20), nullable=False, server_default='system'),
    )
    op.create_index('ix_audit_logs_severity', 'audit_logs', ['severity'])
    op.create_index('ix_audit_logs_category', 'audit_logs', ['category'])

    op.execute(BACKFILL_SQL)

    # Rows are backfilled; drop the defaults so classify() at the
    # create_audit_log choke point stays the single source of truth.
    op.alter_column('audit_logs', 'severity', server_default=None)
    op.alter_column('audit_logs', 'category', server_default=None)


def downgrade() -> None:
    op.drop_index('ix_audit_logs_category', table_name='audit_logs')
    op.drop_index('ix_audit_logs_severity', table_name='audit_logs')
    op.drop_column('audit_logs', 'category')
    op.drop_column('audit_logs', 'severity')
