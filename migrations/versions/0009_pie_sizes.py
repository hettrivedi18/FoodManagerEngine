"""pie sizes: small, xl and xxl

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-23 21:45:00
"""
from alembic import op


revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def allow(sizes):
    # SQLite rebuilds the table to change a check. Menu items and recipe lines point at `recipes`, so
    # their foreign keys must be off while it's replaced, and that can't be switched inside a transaction.
    sqlite = op.get_bind().dialect.name == 'sqlite'
    with op.get_context().autocommit_block():
        if sqlite:
            op.execute('PRAGMA foreign_keys=OFF')
    for table in ('recipes', 'dough_batches'):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_constraint(batch_op.f(f'ck_{table}_size'), type_='check')
            batch_op.create_check_constraint(batch_op.f(f'ck_{table}_size'), f'size IN ({sizes})')
    with op.get_context().autocommit_block():
        if sqlite:
            op.execute('PRAGMA foreign_keys=ON')


def upgrade():
    allow("'xxl', 'xl', 'large', 'medium', 'small'")


def downgrade():
    """Fails, changing nothing, while any recipe or dough batch uses a new size."""
    allow("'large', 'medium'")
