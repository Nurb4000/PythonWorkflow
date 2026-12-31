"""add run queue worker columns

Adds durable queue ownership columns (``claimed_by``, ``heartbeat_at``) and a
queue lookup index to ``workflow_runs``.

Revision ID: a8b9c0d1e2f3
Revises: f7a8b9c0d1e2
Create Date: 2026-12-31 01:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'a8b9c0d1e2f3'
down_revision: str | None = 'f7a8b9c0d1e2'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workflow_runs",
        sa.Column("claimed_by", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "workflow_runs",
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "idx_workflow_runs_queue",
        "workflow_runs",
        ["status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_workflow_runs_queue", table_name="workflow_runs")
    op.drop_column("workflow_runs", "heartbeat_at")
    op.drop_column("workflow_runs", "claimed_by")
