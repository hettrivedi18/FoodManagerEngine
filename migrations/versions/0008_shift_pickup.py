"""shift pickup

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-23 21:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None

KINDS = "'sick', 'time_off', 'swap', 'pay_advance'"


def allow(kinds):
    with op.batch_alter_table('requests', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('ck_requests_kind'), type_='check')
        batch_op.create_check_constraint(batch_op.f('ck_requests_kind'), f"kind IN ({kinds})")


def upgrade():
    # Not a batch: that could rebuild `staff_profiles`, which fails while other rows point at it.
    op.add_column('staff_profiles', sa.Column('also_jobs', sa.JSON(), nullable=False, server_default='[]'))
    allow(f"{KINDS}, 'pickup'")


def downgrade():
    op.execute("DELETE FROM requests WHERE kind = 'pickup'")
    allow(KINDS)
    op.drop_column('staff_profiles', 'also_jobs')
