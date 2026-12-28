"""Add task delegation, escalation state, comments, and attachments

Adds tasks.delegated_to_user_id, tasks.escalation_level, tasks.escalated_at and
the task_comments and task_attachments tables. Merges the two previous heads
(u1v2w3x4y5z6 scheduled reports, v2w3x4y5z6a7 KB enhancements) into one.

Revision ID: w3x4y5z6a7b8
Revises: u1v2w3x4y5z6, v2w3x4y5z6a7
Create Date: 2026-12-28 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'w3x4y5z6a7b8'
down_revision: Union[str, tuple, None] = ('u1v2w3x4y5z6', 'v2w3x4y5z6a7')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(conn, table, column):
    return conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
        "WHERE table_name = :t AND column_name = :c)"
    ), {"t": table, "c": column}).scalar()


def _table_exists(conn, table):
    return conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = :t)"
    ), {"t": table}).scalar()


def upgrade() -> None:
    conn = op.get_bind()

    if not _column_exists(conn, 'tasks', 'delegated_to_user_id'):
        op.add_column('tasks', sa.Column('delegated_to_user_id', sa.Integer(), nullable=True))
        op.create_foreign_key(
            'fk_tasks_delegated_to_user', 'tasks', 'users',
            ['delegated_to_user_id'], ['id'], ondelete='SET NULL'
        )
    if not _column_exists(conn, 'tasks', 'escalation_level'):
        op.add_column('tasks', sa.Column('escalation_level', sa.Integer(), nullable=True,
                                         server_default='0'))
    if not _column_exists(conn, 'tasks', 'escalated_at'):
        op.add_column('tasks', sa.Column('escalated_at', sa.DateTime(timezone=True), nullable=True))

    if not _table_exists(conn, 'task_comments'):
        op.create_table(
            'task_comments',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('task_id', sa.Integer(), nullable=False),
            sa.Column('author_id', sa.Integer(), nullable=True),
            sa.Column('body', sa.Text(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['author_id'], ['users.id'], ondelete='SET NULL'),
        )
        op.create_index('ix_task_comments_id', 'task_comments', ['id'])
        op.create_index('ix_task_comments_task_id', 'task_comments', ['task_id'])

    if not _table_exists(conn, 'task_attachments'):
        op.create_table(
            'task_attachments',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('task_id', sa.Integer(), nullable=False),
            sa.Column('uploaded_by_id', sa.Integer(), nullable=True),
            sa.Column('filename', sa.String(length=255), nullable=False),
            sa.Column('content_type', sa.String(length=120), nullable=True),
            sa.Column('size_bytes', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('stored_path', sa.String(length=500), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['uploaded_by_id'], ['users.id'], ondelete='SET NULL'),
        )
        op.create_index('ix_task_attachments_id', 'task_attachments', ['id'])
        op.create_index('ix_task_attachments_task_id', 'task_attachments', ['task_id'])


def downgrade() -> None:
    conn = op.get_bind()
    if _table_exists(conn, 'task_attachments'):
        op.drop_index('ix_task_attachments_task_id', table_name='task_attachments')
        op.drop_index('ix_task_attachments_id', table_name='task_attachments')
        op.drop_table('task_attachments')
    if _table_exists(conn, 'task_comments'):
        op.drop_index('ix_task_comments_task_id', table_name='task_comments')
        op.drop_index('ix_task_comments_id', table_name='task_comments')
        op.drop_table('task_comments')
    if _column_exists(conn, 'tasks', 'escalated_at'):
        op.drop_column('tasks', 'escalated_at')
    if _column_exists(conn, 'tasks', 'escalation_level'):
        op.drop_column('tasks', 'escalation_level')
    if _column_exists(conn, 'tasks', 'delegated_to_user_id'):
        op.drop_constraint('fk_tasks_delegated_to_user', 'tasks', type_='foreignkey')
        op.drop_column('tasks', 'delegated_to_user_id')
