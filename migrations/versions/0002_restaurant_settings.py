"""restaurant settings

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-23 17:16:06.617577
"""
from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('restaurant_settings',
    sa.Column('sales_tax_rate', sa.String(length=40), nullable=False),
    sa.Column('sales_tax_confirmed_at', sa.DateTime(), nullable=True),
    sa.Column('time_zone', sa.String(length=60), nullable=False),
    sa.Column('wage_region', sa.String(length=10), nullable=False),
    sa.Column('morning_check_time', sa.Time(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("wage_region IN ('upstate', 'downstate')", name=op.f('ck_restaurant_settings_wage_region')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_restaurant_settings_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_restaurant_settings')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_restaurant_settings_restaurant_id_id')),
    sa.UniqueConstraint('restaurant_id', name=op.f('uq_restaurant_settings_restaurant_id'))
    )


def downgrade():
    op.drop_table('restaurant_settings')
