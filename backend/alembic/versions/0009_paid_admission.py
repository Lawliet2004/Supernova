"""Coordinate paid admission across application workers.

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "paid_admission_locks",
        sa.Column("kind", sa.String(length=16), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("paid_admission_locks")
