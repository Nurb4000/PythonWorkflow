"""add oauth2 credential fields and token cache

Adds OAuth2 client-credentials settings and an encrypted cached access
token to the credentials vault.

Revision ID: c7d8e9f0a1b2
Revises: c0d1e2f3a4b5
Create Date: 2026-12-31 05:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'c7d8e9f0a1b2'
down_revision: str | None = 'c0d1e2f3a4b5'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "credentials",
        sa.Column("token_url", sa.String(length=500), nullable=False, server_default=""),
    )
    op.add_column(
        "credentials",
        sa.Column("client_id", sa.String(length=255), nullable=False, server_default=""),
    )
    op.add_column(
        "credentials",
        sa.Column("scope", sa.String(length=500), nullable=False, server_default=""),
    )
    op.add_column(
        "credentials",
        sa.Column("access_token_encrypted", sa.Text(), nullable=True),
    )
    op.add_column(
        "credentials",
        sa.Column("access_token_expires_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("credentials", "access_token_expires_at")
    op.drop_column("credentials", "access_token_encrypted")
    op.drop_column("credentials", "scope")
    op.drop_column("credentials", "client_id")
    op.drop_column("credentials", "token_url")
