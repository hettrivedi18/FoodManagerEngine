"""pizza core

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-23 19:39:06.084985
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('goals',
    sa.Column('metric', sa.String(length=20), nullable=False),
    sa.Column('period', sa.String(length=10), nullable=False),
    sa.Column('target', sa.String(length=40), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("metric IN ('sales', 'food_cost_pct', 'labor_cost_pct', 'waste')", name=op.f('ck_goals_metric')),
    sa.CheckConstraint("period IN ('day', 'week')", name=op.f('ck_goals_period')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_goals_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_goals')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_goals_restaurant_id_id')),
    sa.UniqueConstraint('restaurant_id', 'metric', name=op.f('uq_goals_restaurant_id_metric'))
    )
    op.create_table('complaints',
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('channel', sa.String(length=20), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('happened_at', sa.DateTime(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("channel IN ('phone', 'in_person', 'delivery_app', 'review')", name=op.f('ck_complaints_channel')),
    sa.CheckConstraint("kind IN ('late', 'cold', 'wrong_order', 'quality', 'staff')", name=op.f('ck_complaints_kind')),
    sa.ForeignKeyConstraint(['restaurant_id', 'user_id'], ['users.restaurant_id', 'users.id'], name=op.f('fk_complaints_restaurant_id_user_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_complaints_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_complaints')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_complaints_restaurant_id_id'))
    )
    op.create_table('bill_lines',
    sa.Column('bill_id', sa.Integer(), nullable=False),
    sa.Column('ingredient_id', sa.Integer(), nullable=False),
    sa.Column('packs', sa.Integer(), nullable=False),
    sa.Column('pack_size', sa.String(length=40), nullable=False),
    sa.Column('pack_price_cents', sa.Integer(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id', 'bill_id'], ['bills.restaurant_id', 'bills.id'], name=op.f('fk_bill_lines_restaurant_id_bill_id')),
    sa.ForeignKeyConstraint(['restaurant_id', 'ingredient_id'], ['ingredients.restaurant_id', 'ingredients.id'], name=op.f('fk_bill_lines_restaurant_id_ingredient_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_bill_lines_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_bill_lines')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_bill_lines_restaurant_id_id'))
    )
    # Added empty, filled in for any existing rows, then made required.
    with op.batch_alter_table('dough_batches', schema=None) as batch_op:
        batch_op.add_column(sa.Column('balls_left', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('balls_tossed', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('tossed_on', sa.Date(), nullable=True))
    op.execute("UPDATE dough_batches SET balls_left = balls, balls_tossed = 0")
    with op.batch_alter_table('dough_batches', schema=None) as batch_op:
        batch_op.alter_column('balls_left', existing_type=sa.Integer(), nullable=False)
        batch_op.alter_column('balls_tossed', existing_type=sa.Integer(), nullable=False)

    with op.batch_alter_table('order_lines', schema=None) as batch_op:
        batch_op.add_column(sa.Column('packs_received', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('pack_size', sa.String(length=40), nullable=True))
    op.execute("UPDATE order_lines SET pack_size ="
               " (SELECT pack_size FROM ingredients WHERE ingredients.id = order_lines.ingredient_id)")
    with op.batch_alter_table('order_lines', schema=None) as batch_op:
        batch_op.alter_column('pack_size', existing_type=sa.String(length=40), nullable=False)

    # Not a batch: that rebuilds `orders`, which fails while other rows point at it.
    op.add_column('orders', sa.Column('received_on', sa.Date(), nullable=True))


def downgrade():
    op.drop_column('orders', 'received_on')

    with op.batch_alter_table('order_lines', schema=None) as batch_op:
        batch_op.drop_column('pack_size')
        batch_op.drop_column('packs_received')

    with op.batch_alter_table('dough_batches', schema=None) as batch_op:
        batch_op.drop_column('tossed_on')
        batch_op.drop_column('balls_tossed')
        batch_op.drop_column('balls_left')

    op.drop_table('bill_lines')
    op.drop_table('complaints')
    op.drop_table('goals')
