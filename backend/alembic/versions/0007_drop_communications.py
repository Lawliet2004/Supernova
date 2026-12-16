"""drop communications: outbox, opt-out list, meetings

The Communications feature was removed. This drops the tables 0006 added (their indexes go
with them).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-04
"""
import importlib.util
from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = '0007'
down_revision: str | None = '0006'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ('outbound_messages', 'comms_suppressions', 'meetings'):
        op.execute(f'DROP TABLE IF EXISTS {table}')


def downgrade() -> None:
    # Recreate the tables exactly as 0006 made them (its file name can't be imported directly).
    spec = importlib.util.spec_from_file_location(
        "m0006", Path(__file__).with_name("0006_communications.py"))
    assert spec and spec.loader
    m0006 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m0006)
    m0006.upgrade()
