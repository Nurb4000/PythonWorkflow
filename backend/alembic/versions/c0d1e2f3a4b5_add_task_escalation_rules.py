"""add task escalation rules

Adds ``task_escalation_rules`` for reminder, auto-reassign, manager
escalation and auto-approve/deny rules on human tasks.

Revision ID: c0d1e2f3a4b5
Revises: b9c0d1e2f3a4
Create Date: 2026-12-31 03:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'c0d1e2f3a4b5'
down_revision: str | None = 'b9c0d1e2f3a4'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "task_escalation_rules",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=True),
        sa.Column("workflow_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("trigger_type", sa.String(length=30), nullable=False, server_default="before_due"),
        sa.Column("offset_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("fallback_hours", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=30), nullable=False, server_default="remind"),
        sa.Column("target_user_id", sa.Integer(), nullable=True),
        sa.Column("target_group_id", sa.Integer(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflows.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["target_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["target_group_id"], ["groups.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_task_escalation_rules_id", "task_escalation_rules", ["id"])
    op.create_index("ix_task_escalation_rules_tenant_id", "task_escalation_rules", ["tenant_id"])
    op.create_index("idx_task_escalation_rules_tenant", "task_escalation_rules", ["tenant_id", "enabled"])
    op.create_index("idx_task_escalation_rules_workflow", "task_escalation_rules", ["workflow_id"])


def downgrade() -> None:
    op.drop_index("idx_task_escalation_rules_workflow", table_name="task_escalation_rules")
    op.drop_index("idx_task_escalation_rules_tenant", table_name="task_escalation_rules")
    op.drop_index("ix_task_escalation_rules_tenant_id", table_name="task_escalation_rules")
    op.drop_index("ix_task_escalation_rules_id", table_name="task_escalation_rules")
    op.drop_table("task_escalation_rules")
