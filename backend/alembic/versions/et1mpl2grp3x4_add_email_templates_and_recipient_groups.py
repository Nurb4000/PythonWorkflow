"""add email_templates and recipient_groups tables

Reusable workflow notification templates and named recipient groups.
Both tables are tenant-owned and enforce unique names per tenant.

Revision ID: et1mpl2grp3x4
Revises: f1a2b3c4d5e6
Create Date: 2027-01-02 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'et1mpl2grp3x4'
down_revision: Union[str, None] = 'f1a2b3c4d5e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "email_templates",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_email_templates_tenant_name"),
    )
    op.create_index("ix_email_templates_tenant_id", "email_templates", ["tenant_id"])
    op.create_index("ix_email_templates_name", "email_templates", ["name"])

    op.create_table(
        "recipient_groups",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("emails", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_recipient_groups_tenant_name"),
    )
    op.create_index("ix_recipient_groups_tenant_id", "recipient_groups", ["tenant_id"])
    op.create_index("ix_recipient_groups_name", "recipient_groups", ["name"])


def downgrade() -> None:
    op.drop_index("ix_recipient_groups_name", table_name="recipient_groups")
    op.drop_index("ix_recipient_groups_tenant_id", table_name="recipient_groups")
    op.drop_table("recipient_groups")
    op.drop_index("ix_email_templates_name", table_name="email_templates")
    op.drop_index("ix_email_templates_tenant_id", table_name="email_templates")
    op.drop_table("email_templates")
