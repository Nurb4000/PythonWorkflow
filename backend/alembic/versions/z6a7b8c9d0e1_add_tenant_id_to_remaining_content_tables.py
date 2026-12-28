"""add tenant_id to remaining content tables (N1 phase 3)

Extends tenant isolation from the core workflow/forms tables (p6q7r8s9t0u1) to
the remaining tenant-owned content domains: CMDB, services + KB, marketplace,
reports/scheduled reports, SQL views, field library, custom field definitions,
schedules, date targets and the email processing log.

Each table gains a nullable `tenant_id` FK to `tenants`; existing rows are
backfilled into the seeded "default" tenant so single-tenant deployments keep
working. New rows always carry a tenant_id (set by the app), so isolation is
enforced at the SQL level by app/services/tenant_scoping.py.

Raw DML uses `context.get_bind()` (online-mode Connection) and backfills via a
subquery on the default tenant.

Revision ID: z6a7b8c9d0e1
Revises: y5z6a7b8c9d0
Create Date: 2026-12-28 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import context
from alembic import op
import sqlalchemy as sa


revision: str = 'z6a7b8c9d0e1'
down_revision: Union[str, None] = 'y5z6a7b8c9d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONTENT_TABLES = [
    # CMDB
    "ci_types", "configuration_items", "ci_relationships", "ci_history",
    # Services + knowledge base
    "categories", "services", "knowledge_base_articles",
    "knowledge_base_article_revisions", "knowledge_base_article_comments",
    "knowledge_base_article_ratings",
    # Marketplace
    "marketplace_items", "saved_node_templates",
    # Reports + scheduled reports
    "report_definitions", "scheduled_reports", "scheduled_report_runs",
    # SQL views, field library, custom fields
    "sql_views", "field_definitions", "custom_field_definitions",
    # Schedules, date targets, email log
    "schedules", "date_targets", "email_processing_log",
]


def upgrade() -> None:
    conn = context.get_bind()

    default_id = conn.execute(
        sa.text("SELECT id FROM tenants WHERE slug = 'default'")
    ).scalar_one_or_none()
    if default_id is None:
        conn.execute(sa.text(
            "INSERT INTO tenants (name, slug, is_active) "
            "VALUES ('Default Tenant', 'default', true)"
        ))
        default_id = conn.execute(
            sa.text("SELECT id FROM tenants WHERE slug = 'default'")
        ).scalar_one()

    for table in CONTENT_TABLES:
        op.add_column(table, sa.Column('tenant_id', sa.Integer(), nullable=True))
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        conn.execute(sa.text(
            f"UPDATE {table} SET tenant_id = "
            f"(SELECT id FROM tenants WHERE slug = 'default') WHERE tenant_id IS NULL"
        ))
        op.alter_column(table, "tenant_id", nullable=False)

    for table in CONTENT_TABLES:
        op.create_foreign_key(
            f"fk_{table}_tenant", table, "tenants", ["tenant_id"], ["id"],
        )


def downgrade() -> None:
    for table in reversed(CONTENT_TABLES):
        op.drop_constraint(f"fk_{table}_tenant", table, type_='foreignkey')
    for table in reversed(CONTENT_TABLES):
        op.drop_index(f"ix_{table}_tenant_id", table)
        op.drop_column(table, "tenant_id")
