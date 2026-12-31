"""add workflow test cases and debug sessions

Adds ``workflow_test_cases`` (saved sample inputs + expected outputs) and
``workflow_debug_sessions`` (step-by-step debug state) tables.

Revision ID: b9c0d1e2f3a4
Revises: a8b9c0d1e2f3
Create Date: 2026-12-31 02:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'b9c0d1e2f3a4'
down_revision: str | None = 'a8b9c0d1e2f3'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workflow_test_cases",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=True),
        sa.Column("workflow_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("input_data", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("expected_output", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_passed", sa.Boolean(), nullable=True),
        sa.Column("last_run_result", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflows.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workflow_test_cases_id", "workflow_test_cases", ["id"])
    op.create_index("ix_workflow_test_cases_tenant_id", "workflow_test_cases", ["tenant_id"])
    op.create_index("idx_workflow_test_cases_workflow", "workflow_test_cases", ["workflow_id"])

    op.create_table(
        "workflow_debug_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=True),
        sa.Column("workflow_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="paused"),
        sa.Column("start_step_id", sa.Integer(), nullable=True),
        sa.Column("input_data", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("state", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflows.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workflow_debug_sessions_id", "workflow_debug_sessions", ["id"])
    op.create_index("ix_workflow_debug_sessions_tenant_id", "workflow_debug_sessions", ["tenant_id"])
    op.create_index("idx_workflow_debug_sessions_workflow", "workflow_debug_sessions", ["workflow_id"])


def downgrade() -> None:
    op.drop_index("idx_workflow_debug_sessions_workflow", table_name="workflow_debug_sessions")
    op.drop_index("ix_workflow_debug_sessions_tenant_id", table_name="workflow_debug_sessions")
    op.drop_index("ix_workflow_debug_sessions_id", table_name="workflow_debug_sessions")
    op.drop_table("workflow_debug_sessions")
    op.drop_index("idx_workflow_test_cases_workflow", table_name="workflow_test_cases")
    op.drop_index("ix_workflow_test_cases_tenant_id", table_name="workflow_test_cases")
    op.drop_index("ix_workflow_test_cases_id", table_name="workflow_test_cases")
    op.drop_table("workflow_test_cases")
