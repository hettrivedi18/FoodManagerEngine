"""forecast

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-23 20:17:50.560721
"""
from alembic import op
import sqlalchemy as sa


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('closed_days',
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('reason', sa.String(length=120), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_closed_days_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_closed_days')),
    sa.UniqueConstraint('restaurant_id', 'day', name=op.f('uq_closed_days_restaurant_id_day')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_closed_days_restaurant_id_id'))
    )
    op.create_table('morning_briefs',
    sa.Column('brief_date', sa.Date(), nullable=False),
    sa.Column('lines', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_morning_briefs_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_morning_briefs')),
    sa.UniqueConstraint('restaurant_id', 'brief_date', name=op.f('uq_morning_briefs_restaurant_id_brief_date')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_morning_briefs_restaurant_id_id'))
    )
    op.create_table('staffing_rules',
    sa.Column('job', sa.String(length=20), nullable=False),
    sa.Column('minimum', sa.Integer(), nullable=False),
    sa.Column('pies_per_person', sa.Integer(), nullable=True),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("job IN ('dough_maker', 'pizza_maker', 'oven', 'cashier', 'driver', 'dishwasher')", name=op.f('ck_staffing_rules_job')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_staffing_rules_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_staffing_rules')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_staffing_rules_restaurant_id_id')),
    sa.UniqueConstraint('restaurant_id', 'job', name=op.f('uq_staffing_rules_restaurant_id_job'))
    )
    op.create_table('deal_sales',
    sa.Column('deal_id', sa.Integer(), nullable=False),
    sa.Column('sold_on', sa.Date(), nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id', 'deal_id'], ['deals.restaurant_id', 'deals.id'], name=op.f('fk_deal_sales_restaurant_id_deal_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_deal_sales_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_deal_sales')),
    sa.UniqueConstraint('deal_id', 'sold_on', name=op.f('uq_deal_sales_deal_id_sold_on')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_deal_sales_restaurant_id_id'))
    )
    op.create_table('forecast_runs',
    sa.Column('menu_item_id', sa.Integer(), nullable=False),
    sa.Column('trained_on', sa.Date(), nullable=False),
    sa.Column('days', sa.Integer(), nullable=False),
    sa.Column('method', sa.String(length=10), nullable=False),
    sa.Column('linear_mae', sa.String(length=40), nullable=True),
    sa.Column('boosting_mae', sa.String(length=40), nullable=True),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("method IN ('weekday', 'linear', 'boosting')", name=op.f('ck_forecast_runs_method')),
    sa.ForeignKeyConstraint(['restaurant_id', 'menu_item_id'], ['menu_items.restaurant_id', 'menu_items.id'], name=op.f('fk_forecast_runs_restaurant_id_menu_item_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_forecast_runs_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_forecast_runs')),
    sa.UniqueConstraint('menu_item_id', 'trained_on', name=op.f('uq_forecast_runs_menu_item_id_trained_on')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_forecast_runs_restaurant_id_id'))
    )
    with op.batch_alter_table('restaurant_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('demo_now', sa.DateTime(), nullable=True))



def downgrade():
    with op.batch_alter_table('restaurant_settings', schema=None) as batch_op:
        batch_op.drop_column('demo_now')

    op.drop_table('forecast_runs')
    op.drop_table('deal_sales')
    op.drop_table('staffing_rules')
    op.drop_table('morning_briefs')
    op.drop_table('closed_days')
