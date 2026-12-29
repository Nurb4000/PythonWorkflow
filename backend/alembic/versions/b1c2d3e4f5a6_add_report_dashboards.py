"""add report_dashboards table (T2.2)

Adds saved report dashboards: one table with the dashboard metadata and a JSON
column holding the KPI cards. Each card references a report definition and a
metric (count/sum/avg/min/max/first/last/value). Fresh table, no backfill.
Reversible.

Revision ID: b1c2d3e4f5a6
Revises: a9b8c7d6e5f4
Create Date: 2026-12-29 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# Revision identifiers, used by Alembic.
revision: str = 'b1c2d3e4f5a6'
down_revision: Union[str, None] = 'a9b8c7d6e5f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "report_dashboards",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("cards", sa.JSON(), nullable=True),
        sa.Column("owner_user_id", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_report_dashboards_id", "report_dashboards", ["id"])
    op.create_index("ix_report_dashboards_tenant_id", "report_dashboards", ["tenant_id"])


def downgrade() -> None:
    op.drop_index("ix_report_dashboards_tenant_id", table_name="report_dashboards")
    op.drop_index("ix_report_dashboards_id", table_name="report_dashboards")
    op.drop_table("report_dashboards")
