"""N14: add discarded flag for webhook dead-letter acknowledgements.

Revision ID: y5z6a7b8c9d0
Revises: x4y5z6a7b8c9
Create Date: 2026-12-28
"""
from typing import Sequence, Union

from alembic import op

revision: str = "y5z6a7b8c9d0"
down_revision: Union[str, Sequence[str], None] = "x4y5z6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE webhook_logs "
        "ADD COLUMN IF NOT EXISTS discarded BOOLEAN NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE webhook_logs DROP COLUMN IF EXISTS discarded")
