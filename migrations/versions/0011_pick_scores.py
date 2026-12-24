"""scores of what each shop would really have used

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-24 09:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None

COLUMNS = ('pick_item_mae', 'pick_size_mae', 'pick_shop_mae')


def upgrade():
    for name in COLUMNS:
        op.add_column('forecast_backtests', sa.Column(name, sa.String(length=40), nullable=True))


def downgrade():
    for name in reversed(COLUMNS):
        op.drop_column('forecast_backtests', name)
