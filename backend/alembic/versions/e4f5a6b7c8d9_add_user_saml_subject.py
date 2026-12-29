"""add user saml_subject column (T3.4)

Adds ``users.saml_subject`` to bind a SAML identity provider's NameID to a
local account. Existing rows keep NULL; the value is filled on the first SAML
SSO login. Reversible.

Revision ID: e4f5a6b7c8d9
Revises: d3e4f5a6b7c8
Create Date: 2026-12-29 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# Revision identifiers, used by Alembic.
revision: str = 'e4f5a6b7c8d9'
down_revision: Union[str, None] = 'd3e4f5a6b7c8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("saml_subject", sa.String(length=255), nullable=True))
    op.create_index("ix_users_saml_subject", "users", ["saml_subject"])


def downgrade() -> None:
    op.drop_index("ix_users_saml_subject", table_name="users")
    op.drop_column("users", "saml_subject")
