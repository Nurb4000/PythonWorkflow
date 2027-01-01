"""add per-workflow scope to API tokens

Adds an optional ``workflow_ids`` column (comma-separated workflow ids) to
``api_tokens``. Empty or NULL means the token can trigger any workflow the
token owner can access in their tenants.

Revision ID: f0a1b2c3d4e5
Revises: e9f0a1b2c3d4
Create Date: 2027-01-01 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f0a1b2c3d4e5"
down_revision: str | None = "e9f0a1b2c3d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "api_tokens",
        sa.Column("workflow_ids", sa.String(length=500), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("api_tokens", "workflow_ids")
