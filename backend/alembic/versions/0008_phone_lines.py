"""phone lines: call Jarvis from a phone through a voice platform (Vapi)

Adds ``phone_lines``: one row per user with the SHA-256 of the line key the voice platform
sends, the allowed caller numbers and the last refused caller.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-15
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = '0008'
down_revision: str | None = '0007'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('phone_lines',
    sa.Column('user_id', sa.String(length=128), nullable=False),
    sa.Column('key_hash', sa.String(length=64), nullable=False),
    sa.Column('key_hint', sa.String(length=8), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('allowed_callers', sa.JSON(), nullable=False),
    sa.Column('last_refused', sa.String(length=32), nullable=True),
    sa.Column('last_refused_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_call_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('user_id'),
    sa.UniqueConstraint('key_hash')
    )


def downgrade() -> None:
    op.drop_table('phone_lines')
