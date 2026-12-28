"""N12: add indexes for tenant/status/date filters.

Adds composite and single-column indexes on workflows, workflow_runs, tasks and
schedules that back the tenant-scoped list, status and date filters. Uses
IF NOT EXISTS so re-running after a metadata create_all is safe.

Revision ID: x4y5z6a7b8c9
Revises: w3x4y5z6a7b8
Create Date: 2026-12-28
"""
from typing import Sequence, Union

from alembic import op

revision: str = "x4y5z6a7b8c9"
down_revision: Union[str, Sequence[str], None] = "w3x4y5z6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEXES = [
    ("idx_workflows_tenant_active", "workflows", "tenant_id, is_active"),
    ("idx_workflows_tenant_published", "workflows", "tenant_id, is_published"),
    ("idx_workflows_created_at", "workflows", "created_at"),
    ("idx_workflow_runs_tenant_status", "workflow_runs", "tenant_id, status"),
    ("idx_workflow_runs_tenant_created", "workflow_runs", "tenant_id, created_at"),
    ("idx_workflow_runs_workflow_id", "workflow_runs", "workflow_id"),
    ("idx_tasks_tenant_status", "tasks", "tenant_id, status"),
    ("idx_tasks_created_at", "tasks", "created_at"),
    ("idx_schedules_enabled_next_run", "schedules", "is_enabled, next_run_at"),
    ("idx_schedules_workflow_id", "schedules", "workflow_id"),
]


def upgrade() -> None:
    for name, table, columns in INDEXES:
        op.execute(f'CREATE INDEX IF NOT EXISTS "{name}" ON "{table}" ({columns})')


def downgrade() -> None:
    for name, _table, _columns in reversed(INDEXES):
        op.execute(f'DROP INDEX IF EXISTS "{name}"')
