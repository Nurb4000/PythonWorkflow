"""Add KB article authorship, version history, comments, and ratings

Adds a created_by column to knowledge_base_articles and three new tables:
knowledge_base_article_revisions, knowledge_base_article_comments,
knowledge_base_article_ratings.

Revision ID: v2w3x4y5z6a7
Revises: g7h8i9j0k1l2
Create Date: 2026-12-23 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'v2w3x4y5z6a7'
down_revision: Union[str, None] = 'g7h8i9j0k1l2'
branch_labels: Union[tuple, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # created_by column on knowledge_base_articles
    exists = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'knowledge_base_articles' AND column_name = 'created_by')"
    )).scalar()
    if not exists:
        op.add_column('knowledge_base_articles',
                      sa.Column('created_by', sa.Integer(), nullable=True))
        op.create_foreign_key(
            'fk_kb_articles_created_by_users', 'knowledge_base_articles', 'users',
            ['created_by'], ['id'], ondelete='SET NULL'
        )

    # knowledge_base_article_revisions
    exists = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'knowledge_base_article_revisions')"
    )).scalar()
    if not exists:
        op.create_table(
            'knowledge_base_article_revisions',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('article_id', sa.Integer(), nullable=False),
            sa.Column('version_number', sa.Integer(), nullable=False),
            sa.Column('title', sa.String(length=255), nullable=False),
            sa.Column('slug', sa.String(length=255), nullable=False),
            sa.Column('content', sa.Text(), nullable=True),
            sa.Column('service_id', sa.Integer(), nullable=True),
            sa.Column('is_published', sa.Boolean(), nullable=True),
            sa.Column('is_featured', sa.Boolean(), nullable=True),
            sa.Column('display_order', sa.Integer(), nullable=True),
            sa.Column('sort_order', sa.Integer(), nullable=True),
            sa.Column('created_by', sa.Integer(), nullable=True),
            sa.Column('change_note', sa.String(length=1000), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['article_id'], ['knowledge_base_articles.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
            sa.ForeignKeyConstraint(['service_id'], ['services.id'], ondelete='SET NULL'),
        )
        op.create_index(
            'ix_kb_article_revisions_article_id', 'knowledge_base_article_revisions', ['article_id']
        )
        op.create_index(
            'ix_kb_article_revisions_id', 'knowledge_base_article_revisions', ['id']
        )

    # knowledge_base_article_comments
    exists = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'knowledge_base_article_comments')"
    )).scalar()
    if not exists:
        op.create_table(
            'knowledge_base_article_comments',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('article_id', sa.Integer(), nullable=False),
            sa.Column('author_id', sa.Integer(), nullable=False),
            sa.Column('body', sa.Text(), nullable=False),
            sa.Column('is_approved', sa.Boolean(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['article_id'], ['knowledge_base_articles.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['author_id'], ['users.id'], ondelete='CASCADE'),
        )
        op.create_index(
            'ix_kb_article_comments_article_id', 'knowledge_base_article_comments', ['article_id']
        )
        op.create_index(
            'ix_kb_article_comments_id', 'knowledge_base_article_comments', ['id']
        )

    # knowledge_base_article_ratings
    exists = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'knowledge_base_article_ratings')"
    )).scalar()
    if not exists:
        op.create_table(
            'knowledge_base_article_ratings',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('article_id', sa.Integer(), nullable=False),
            sa.Column('user_id', sa.Integer(), nullable=False),
            sa.Column('helpful', sa.Boolean(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('article_id', 'user_id', name='uk_kb_rating_article_user'),
            sa.ForeignKeyConstraint(['article_id'], ['knowledge_base_articles.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        )
        op.create_index(
            'ix_kb_article_ratings_article_id', 'knowledge_base_article_ratings', ['article_id']
        )
        op.create_index(
            'ix_kb_article_ratings_id', 'knowledge_base_article_ratings', ['id']
        )


def downgrade() -> None:
    conn = op.get_bind()

    for table in ('knowledge_base_article_ratings', 'knowledge_base_article_comments', 'knowledge_base_article_revisions'):
        exists = conn.execute(sa.text(
            f"SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = '{table}')"
        )).scalar()
        if exists:
            op.drop_table(table)

    exists = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'knowledge_base_articles' AND column_name = 'created_by')"
    )).scalar()
    if exists:
        op.drop_constraint('fk_kb_articles_created_by_users', 'knowledge_base_articles', type_='foreignkey')
        op.drop_column('knowledge_base_articles', 'created_by')
