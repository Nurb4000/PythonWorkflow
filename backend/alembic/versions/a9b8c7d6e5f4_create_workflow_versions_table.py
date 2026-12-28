"""create workflow_versions table (T4.6 empty-database migration fix)

The workflow version-history table was never created by any Alembic revision
(it only existed via ``Base.metadata.create_all`` in development). Add it so a
fresh database built with ``alembic upgrade head`` has version history.

Revision ID: a9b8c7d6e5f4
Revises: z6a7b8c9d0e1
Create Date: 2026-12-28 23:45:00.000000

"""
from typing import Sequence, Union

from alembic import context
from alembic import op
import sqlalchemy as sa


revision: str = 'a9b8c7d6e5f4'
down_revision: Union[str, Sequence[str], None] = 'z6a7b8c9d0e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = context.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table('workflow_versions'):
        return
    op.create_table(
        'workflow_versions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('workflow_id', sa.Integer(),
                  sa.ForeignKey('workflows.id', ondelete='CASCADE'), nullable=False),
        sa.Column('version_number', sa.Integer(), nullable=False),
        sa.Column('label', sa.String(length=255), nullable=True),
        sa.Column('snapshot', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True),
                  server_default=sa.text('now()'), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_workflow_versions_id', 'workflow_versions', ['id'])
    op.create_index('ix_workflow_versions_workflow_id', 'workflow_versions', ['workflow_id'])
    op.create_index('idx_workflow_versions_workflow', 'workflow_versions', ['workflow_id'])


def downgrade() -> None:
    conn = context.get_bind()
    insp = sa.inspect(conn)
    if not insp.has_table('workflow_versions'):
        return
    op.drop_index('idx_workflow_versions_workflow', table_name='workflow_versions')
    op.drop_index('ix_workflow_versions_workflow_id', table_name='workflow_versions')
    op.drop_index('ix_workflow_versions_id', table_name='workflow_versions')
    op.drop_table('workflow_versions')
