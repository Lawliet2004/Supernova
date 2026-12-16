"""users and per-user ownership

Adds the ``users`` table (Firebase accounts) and a ``user_id`` owner column to every table
that holds per-user data. Rows that already exist belong to the ``local`` user, which is the
owner used when auth is off or uses the shared access token.

``verified_domains`` moves from a ``domain`` primary key to ``(user_id, domain)``, so each
account proves domain ownership for itself. The table is rebuilt (copy, drop, rename), which
works the same on SQLite and Postgres.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-03
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = '0004'
down_revision: str | None = '0003'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOCAL = sa.text("'local'")
OWNED = ("conversations", "tasks", "usage_records", "security_audit_log")


def upgrade() -> None:
    op.create_table('users',
    sa.Column('id', sa.String(length=128), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=True),
    sa.Column('email_verified', sa.Boolean(), nullable=False),
    sa.Column('display_name', sa.String(length=200), nullable=True),
    sa.Column('photo_url', sa.String(length=2048), nullable=True),
    sa.Column('sign_in_provider', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_users_email'), ['email'], unique=False)

    for table in OWNED:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column('user_id', sa.String(length=128), nullable=False,
                                          server_default=LOCAL))
            batch_op.create_index(batch_op.f(f'ix_{table}_user_id'), ['user_id'], unique=False)

    op.create_table('verified_domains_new',
    sa.Column('user_id', sa.String(length=128), nullable=False, server_default=LOCAL),
    sa.Column('domain', sa.String(length=253), nullable=False),
    sa.Column('token', sa.String(length=64), nullable=False),
    sa.Column('method', sa.String(length=8), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('user_id', 'domain', name='pk_verified_domains')
    )
    op.execute("INSERT INTO verified_domains_new (user_id, domain, token, method, created_at, "
               "verified_at) SELECT 'local', domain, token, method, created_at, verified_at "
               "FROM verified_domains")
    op.drop_table('verified_domains')
    op.rename_table('verified_domains_new', 'verified_domains')


def downgrade() -> None:
    op.create_table('verified_domains_old',
    sa.Column('domain', sa.String(length=253), nullable=False),
    sa.Column('token', sa.String(length=64), nullable=False),
    sa.Column('method', sa.String(length=8), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('domain')
    )
    # Only the local owner's proofs survive a downgrade (the old table had one row per domain).
    op.execute("INSERT INTO verified_domains_old (domain, token, method, created_at, "
               "verified_at) SELECT domain, token, method, created_at, verified_at "
               "FROM verified_domains WHERE user_id = 'local'")
    op.drop_table('verified_domains')
    op.rename_table('verified_domains_old', 'verified_domains')

    for table in reversed(OWNED):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_index(batch_op.f(f'ix_{table}_user_id'))
            batch_op.drop_column('user_id')

    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_users_email'))
    op.drop_table('users')
