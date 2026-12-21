"""add retry_url to webhook_logs table (Feature-Plan T5.4)

Enables operators to replay a single failed outbound webhook delivery without
re-executing the upstream workflow that produced it (POST
/webhook-logs/{id}/retry).

The persisted ``endpoint`` column is sanitized on write -- query strings are
dropped and opaque path segments of 20+ characters are masked to ``***`` --
because Slack/webhook URLs themselves are credentials. A faithful replay needs
the *real* URL, so this adds a separate ``retry_url`` column holding the full,
un-redacted delivery target. It is NULL for inbound rows (nothing to replay) and
is never returned by ``serialize_log``, so list/detail responses stay redacted.

The column is nullable and carries no constraint: it is populated opportunistically
by ``webhook_log_service.log_webhook_event`` for outgoing attempts, so existing
rows simply have NULL until they are retried/re-logged. No backfill required.

Revision ID: t0u1v2w3x4y5
Revises: m9n0o1p2q3r4
Create Date: 2026-12-18 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import context
from alembic import op
import sqlalchemy as sa


# Revision identifiers, used by Alembic.
revision: str = 't0u1v2w3x4y5'
down_revision: Union[str, None] = 'm9n0o1p2q3r4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'webhook_logs',
        sa.Column('retry_url', sa.String(length=2000), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('webhook_logs', 'retry_url')
