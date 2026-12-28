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

    # T4.6: the base schema migration never created the notifications table
    # (it only existed via create_all in development). Create it here when
    # missing so `alembic upgrade head` works on an empty database. Existing
    # databases already have the table, so this branch is skipped for them.
    insp = sa.inspect(conn)
    if not insp.has_table('notifications'):
        op.create_table(
            'notifications',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('title', sa.String(length=255), nullable=False),
            sa.Column('message', sa.Text(), nullable=True),
            sa.Column('type', sa.String(length=50), nullable=False, server_default='info'),
            sa.Column('is_read', sa.Boolean(), nullable=False, server_default=sa.text('false')),
            sa.Column('related_entity_type', sa.String(length=50), nullable=True),
            sa.Column('related_entity_id', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True),
                      server_default=sa.text('now()'), nullable=True),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_notifications_id', 'notifications', ['id'])
        op.create_index('ix_notifications_user_id', 'notifications', ['user_id'])
        op.create_index('ix_notifications_type', 'notifications', ['type'])
        op.create_index('ix_notifications_is_read', 'notifications', ['is_read'])
        op.create_index('ix_notifications_created_at', 'notifications', ['created_at'])
        op.create_index('idx_notifications_user_unread', 'notifications', ['user_id', 'is_read'])
        op.create_index('idx_notifications_created_at', 'notifications', ['created_at'])

    insp = sa.inspect(conn)
    if 'tenant_id' not in [c['name'] for c in insp.get_columns('notifications')]:
        op.add_column('notifications', sa.Column('tenant_id', sa.Integer(), nullable=True))
    if 'ix_notifications_tenant_id' not in [i['name'] for i in insp.get_indexes('notifications')]:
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
    conn = context.get_bind()
    insp = sa.inspect(conn)
    if not insp.has_table('notifications'):
        return
    fks = [fk['name'] for fk in insp.get_foreign_keys('notifications')]
    if "fk_notifications_tenant" in fks:
        op.drop_constraint("fk_notifications_tenant", "notifications", type_='foreignkey')
    if 'tenant_id' not in [c['name'] for c in insp.get_columns('notifications')]:
        return
    if "ix_notifications_tenant_id" in [i['name'] for i in insp.get_indexes('notifications')]:
        op.drop_index("ix_notifications_tenant_id", table_name="notifications")
    op.alter_column('notifications', "tenant_id", nullable=True)
    op.drop_column('notifications', "tenant_id")
