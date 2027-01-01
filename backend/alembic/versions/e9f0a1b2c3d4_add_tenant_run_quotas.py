"""add per-tenant run quota columns

Adds optional run quota limits to ``tenants``: concurrent runs, run duration,
steps per run and run input size. Zero means no tenant-specific limit.

Revision ID: e9f0a1b2c3d4
Revises: d8e9f0a1b2c3
Create Date: 2027-01-01 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e9f0a1b2c3d4"
down_revision: str | None = "d8e9f0a1b2c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for name in (
        "max_concurrent_runs",
        "max_run_duration_seconds",
        "max_steps_per_run",
        "max_run_input_bytes",
    ):
        op.add_column(
            "tenants",
            sa.Column(name, sa.Integer(), server_default="0", nullable=False),
        )


def downgrade() -> None:
    for name in (
        "max_run_input_bytes",
        "max_steps_per_run",
        "max_run_duration_seconds",
        "max_concurrent_runs",
    ):
        op.drop_column("tenants", name)
