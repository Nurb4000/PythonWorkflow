"""add tenant_id to notifications table (Feature-Plan §3.1 / gap 3.7, part 3)

Extends tenant isolation to in-app notifications. Notifications are user-owned but
must also be scoped to the owner's tenant so one tenant can never read another's
inbox. Previously notifications.py applied scope_current_tenant(select(Notification))
but the table had no tenant_id column, so the scoping helper emitted raw
`tenant_id = <id>` SQL that failed for real tenant users (the actively-broken path
called out in gap 3.7).

Each notification gains a nullable `tenant_id` FK to `tenants`. Existing rows are
backfilled from their owning user's tenant_id (correct per-tenant attribution); any
row whose user has no tenant (or an orphaned user_id) falls back to the seeded
"default" tenant so single-tenant deployments keep working. New rows always carry a
tenant_id (set by notification_service.notify), and reads are enforced at the SQL
level by app/services/tenant_scoping.py, which now also fails closed on any model
that is scoped but lacks the column.

Revision ID: m9n0o1p2q3r4
Revises: r8s9t0u1v2w3
Create Date: 2026-12-18 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import context
from alembic import op
import sqlalchemy as sa


# Revision identifiers, used by Alembic.
revision: str = 'm9n0o1p2q3r4'
down_revision: Union[str, None] = 'r8s9t0u1v2w3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = context.get_bind()

    # Ensure the default tenant exists before backfill (idempotent with o5p6...).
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

    op.add_column('notifications', sa.Column('tenant_id', sa.Integer(), nullable=True))
    op.create_index(f"ix_notifications_tenant_id", 'notifications', ["tenant_id"])

    # 1) Backfill existing rows from their owning user's tenant (correct per-tenant
    #    attribution). Only touch rows that have a matching user.
    conn.execute(sa.text(
        "UPDATE notifications SET tenant_id = "
        "(SELECT users.tenant_id FROM users WHERE users.id = notifications.user_id) "
        "WHERE tenant_id IS NULL "
        "AND EXISTS (SELECT 1 FROM users WHERE users.id = notifications.user_id)"
    ))
    # 2) Fallback: any remaining NULL (user with no tenant, or orphaned user_id) -> default.
    conn.execute(sa.text(
        "UPDATE notifications SET tenant_id = (SELECT id FROM tenants WHERE slug = 'default') "
        "WHERE tenant_id IS NULL"
    ))

    # Enforce NOT NULL once every row is attributed, then add the FK for integrity.
    op.alter_column('notifications', "tenant_id", nullable=False)
    op.create_foreign_key(
        "fk_notifications_tenant", "notifications", "tenants", ["tenant_id"], ["id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_notifications_tenant", "notifications", type_='foreignkey')
    op.drop_index("ix_notifications_tenant_id", table_name="notifications")
    op.alter_column('notifications', "tenant_id", nullable=True)
    op.drop_column('notifications', "tenant_id")
