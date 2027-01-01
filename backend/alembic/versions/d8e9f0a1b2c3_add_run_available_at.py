"""Add available_at to workflow_runs for delayed automatic retries.

Revision ID: d8e9f0a1b2c3
Revises: c7d8e9f0a1b2
Create Date: 2027-01-01
"""

from alembic import op
import sqlalchemy as sa

revision = "d8e9f0a1b2c3"
down_revision = "c7d8e9f0a1b2"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "workflow_runs",
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_column("workflow_runs", "available_at")
