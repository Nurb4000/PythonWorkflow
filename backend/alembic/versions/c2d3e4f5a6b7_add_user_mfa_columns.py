"""add user MFA TOTP columns (T3.3)

Adds ``mfa_secret`` (base32 TOTP secret) and ``mfa_last_used_counter`` (last
accepted time step, for replay protection) to ``users``. Existing rows keep
``mfa_enabled`` as-is; a user with the flag but no secret is treated as not
enrolled at login until they enroll. Reversible.

Revision ID: c2d3e4f5a6b7
Revises: b1c2d3e4f5a6
Create Date: 2026-12-29 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# Revision identifiers, used by Alembic.
revision: str = 'c2d3e4f5a6b7'
down_revision: Union[str, None] = 'b1c2d3e4f5a6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("mfa_secret", sa.String(length=64), nullable=True))
    op.add_column("users", sa.Column("mfa_last_used_counter", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "mfa_last_used_counter")
    op.drop_column("users", "mfa_secret")
