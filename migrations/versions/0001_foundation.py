"""foundation

Revision ID: 0001
Revises: 
Create Date: 2026-12-23 16:36:55.675308
"""
from alembic import op
import sqlalchemy as sa


revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('restaurants',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('slug', sa.String(length=60), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_restaurants')),
    sa.UniqueConstraint('slug', name=op.f('uq_restaurants_slug'))
    )
    op.create_table('settings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('key', sa.String(length=80), nullable=False),
    sa.Column('value', sa.Text(), nullable=False),
    sa.Column('effective_on', sa.Date(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_settings')),
    sa.UniqueConstraint('key', 'effective_on', name=op.f('uq_settings_key_effective_on'))
    )
    op.create_table('deals',
    sa.Column('title', sa.String(length=120), nullable=False),
    sa.Column('items', sa.JSON(), nullable=False),
    sa.Column('price_cents', sa.Integer(), nullable=False),
    sa.Column('starts_on', sa.Date(), nullable=False),
    sa.Column('ends_on', sa.Date(), nullable=False),
    sa.Column('weekdays', sa.JSON(), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("status IN ('draft', 'live', 'ended')", name=op.f('ck_deals_status')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_deals_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_deals')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_deals_restaurant_id_id'))
    )
    op.create_table('dough_batches',
    sa.Column('made_on', sa.Date(), nullable=False),
    sa.Column('size', sa.String(length=10), nullable=False),
    sa.Column('balls', sa.Integer(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("size IN ('large', 'medium')", name=op.f('ck_dough_batches_size')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_dough_batches_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_dough_batches')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_dough_batches_restaurant_id_id'))
    )
    op.create_table('events',
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('event_date', sa.Date(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("kind IN ('holiday', 'game', 'custom')", name=op.f('ck_events_kind')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_events_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_events')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_events_restaurant_id_id'))
    )
    op.create_table('ingredients',
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('unit', sa.String(length=10), nullable=False),
    sa.Column('pack_label', sa.String(length=80), nullable=False),
    sa.Column('pack_size', sa.String(length=40), nullable=False),
    sa.Column('pack_price_cents', sa.Integer(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("unit IN ('lb', 'oz', 'each')", name=op.f('ck_ingredients_unit')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_ingredients_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ingredients')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_ingredients_restaurant_id_id')),
    sa.UniqueConstraint('restaurant_id', 'name', name=op.f('uq_ingredients_restaurant_id_name'))
    )
    op.create_table('recipes',
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('size', sa.String(length=10), nullable=False),
    sa.Column('dough_ball_oz', sa.String(length=40), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("size IN ('large', 'medium')", name=op.f('ck_recipes_size')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_recipes_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_recipes')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_recipes_restaurant_id_id')),
    sa.UniqueConstraint('restaurant_id', 'name', name=op.f('uq_recipes_restaurant_id_name'))
    )
    op.create_table('schedules',
    sa.Column('week_start', sa.Date(), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("status IN ('draft', 'published')", name=op.f('ck_schedules_status')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_schedules_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_schedules')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_schedules_restaurant_id_id')),
    sa.UniqueConstraint('restaurant_id', 'week_start', name=op.f('uq_schedules_restaurant_id_week_start'))
    )
    op.create_table('suppliers',
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('email', sa.String(length=254), nullable=True),
    sa.Column('phone', sa.String(length=40), nullable=True),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_suppliers_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_suppliers')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_suppliers_restaurant_id_id'))
    )
    op.create_table('users',
    sa.Column('email', sa.String(length=254), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('role', sa.String(length=20), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=True),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("role IN ('manager', 'staff')", name=op.f('ck_users_role')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_users_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('email', name=op.f('uq_users_email')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_users_restaurant_id_id'))
    )
    op.create_table('audit_log',
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('action', sa.String(length=80), nullable=False),
    sa.Column('details', sa.JSON(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id', 'user_id'], ['users.restaurant_id', 'users.id'], name=op.f('fk_audit_log_restaurant_id_user_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_audit_log_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_log')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_audit_log_restaurant_id_id'))
    )
    op.create_table('inventory_counts',
    sa.Column('ingredient_id', sa.Integer(), nullable=False),
    sa.Column('counted_on', sa.Date(), nullable=False),
    sa.Column('quantity', sa.String(length=40), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id', 'ingredient_id'], ['ingredients.restaurant_id', 'ingredients.id'], name=op.f('fk_inventory_counts_restaurant_id_ingredient_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_inventory_counts_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_inventory_counts')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_inventory_counts_restaurant_id_id'))
    )
    op.create_table('menu_items',
    sa.Column('recipe_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('price_cents', sa.Integer(), nullable=False),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id', 'recipe_id'], ['recipes.restaurant_id', 'recipes.id'], name=op.f('fk_menu_items_restaurant_id_recipe_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_menu_items_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_menu_items')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_menu_items_restaurant_id_id')),
    sa.UniqueConstraint('restaurant_id', 'name', name=op.f('uq_menu_items_restaurant_id_name'))
    )
    op.create_table('notifications',
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('read_at', sa.DateTime(), nullable=True),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id', 'user_id'], ['users.restaurant_id', 'users.id'], name=op.f('fk_notifications_restaurant_id_user_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_notifications_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_notifications')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_notifications_restaurant_id_id'))
    )
    op.create_table('orders',
    sa.Column('supplier_id', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('needed_on', sa.Date(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("status IN ('draft', 'approved', 'sent', 'received')", name=op.f('ck_orders_status')),
    sa.ForeignKeyConstraint(['restaurant_id', 'supplier_id'], ['suppliers.restaurant_id', 'suppliers.id'], name=op.f('fk_orders_restaurant_id_supplier_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_orders_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_orders')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_orders_restaurant_id_id'))
    )
    op.create_table('price_history',
    sa.Column('ingredient_id', sa.Integer(), nullable=False),
    sa.Column('pack_size', sa.String(length=40), nullable=False),
    sa.Column('pack_price_cents', sa.Integer(), nullable=False),
    sa.Column('effective_on', sa.Date(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id', 'ingredient_id'], ['ingredients.restaurant_id', 'ingredients.id'], name=op.f('fk_price_history_restaurant_id_ingredient_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_price_history_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_price_history')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_price_history_restaurant_id_id'))
    )
    op.create_table('recipe_lines',
    sa.Column('recipe_id', sa.Integer(), nullable=False),
    sa.Column('ingredient_id', sa.Integer(), nullable=False),
    sa.Column('portion', sa.String(length=40), nullable=False),
    sa.Column('unit', sa.String(length=10), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("unit IN ('lb', 'oz', 'each')", name=op.f('ck_recipe_lines_unit')),
    sa.ForeignKeyConstraint(['restaurant_id', 'ingredient_id'], ['ingredients.restaurant_id', 'ingredients.id'], name=op.f('fk_recipe_lines_restaurant_id_ingredient_id')),
    sa.ForeignKeyConstraint(['restaurant_id', 'recipe_id'], ['recipes.restaurant_id', 'recipes.id'], name=op.f('fk_recipe_lines_restaurant_id_recipe_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_recipe_lines_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_recipe_lines')),
    sa.UniqueConstraint('recipe_id', 'ingredient_id', name=op.f('uq_recipe_lines_recipe_id_ingredient_id')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_recipe_lines_restaurant_id_id'))
    )
    op.create_table('staff_profiles',
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('job', sa.String(length=20), nullable=False),
    sa.Column('hourly_wage_cents', sa.Integer(), nullable=False),
    sa.Column('hired_on', sa.Date(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("job IN ('dough_maker', 'pizza_maker', 'oven', 'cashier', 'driver', 'dishwasher')", name=op.f('ck_staff_profiles_job')),
    sa.ForeignKeyConstraint(['restaurant_id', 'user_id'], ['users.restaurant_id', 'users.id'], name=op.f('fk_staff_profiles_restaurant_id_user_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_staff_profiles_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_staff_profiles')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_staff_profiles_restaurant_id_id')),
    sa.UniqueConstraint('user_id', name=op.f('uq_staff_profiles_user_id'))
    )
    op.create_table('bills',
    sa.Column('supplier_id', sa.Integer(), nullable=False),
    sa.Column('order_id', sa.Integer(), nullable=True),
    sa.Column('number', sa.String(length=60), nullable=True),
    sa.Column('total_cents', sa.Integer(), nullable=False),
    sa.Column('billed_on', sa.Date(), nullable=False),
    sa.Column('due_on', sa.Date(), nullable=True),
    sa.Column('paid_on', sa.Date(), nullable=True),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id', 'order_id'], ['orders.restaurant_id', 'orders.id'], name=op.f('fk_bills_restaurant_id_order_id')),
    sa.ForeignKeyConstraint(['restaurant_id', 'supplier_id'], ['suppliers.restaurant_id', 'suppliers.id'], name=op.f('fk_bills_restaurant_id_supplier_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_bills_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_bills')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_bills_restaurant_id_id'))
    )
    op.create_table('daily_sales',
    sa.Column('menu_item_id', sa.Integer(), nullable=False),
    sa.Column('sold_on', sa.Date(), nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id', 'menu_item_id'], ['menu_items.restaurant_id', 'menu_items.id'], name=op.f('fk_daily_sales_restaurant_id_menu_item_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_daily_sales_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_daily_sales')),
    sa.UniqueConstraint('menu_item_id', 'sold_on', name=op.f('uq_daily_sales_menu_item_id_sold_on')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_daily_sales_restaurant_id_id'))
    )
    op.create_table('order_lines',
    sa.Column('order_id', sa.Integer(), nullable=False),
    sa.Column('ingredient_id', sa.Integer(), nullable=False),
    sa.Column('packs', sa.Integer(), nullable=False),
    sa.Column('pack_price_cents', sa.Integer(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id', 'ingredient_id'], ['ingredients.restaurant_id', 'ingredients.id'], name=op.f('fk_order_lines_restaurant_id_ingredient_id')),
    sa.ForeignKeyConstraint(['restaurant_id', 'order_id'], ['orders.restaurant_id', 'orders.id'], name=op.f('fk_order_lines_restaurant_id_order_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_order_lines_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_order_lines')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_order_lines_restaurant_id_id'))
    )
    op.create_table('shifts',
    sa.Column('schedule_id', sa.Integer(), nullable=False),
    sa.Column('staff_profile_id', sa.Integer(), nullable=True),
    sa.Column('job', sa.String(length=20), nullable=False),
    sa.Column('starts_at', sa.DateTime(), nullable=False),
    sa.Column('ends_at', sa.DateTime(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("job IN ('dough_maker', 'pizza_maker', 'oven', 'cashier', 'driver', 'dishwasher')", name=op.f('ck_shifts_job')),
    sa.ForeignKeyConstraint(['restaurant_id', 'schedule_id'], ['schedules.restaurant_id', 'schedules.id'], name=op.f('fk_shifts_restaurant_id_schedule_id')),
    sa.ForeignKeyConstraint(['restaurant_id', 'staff_profile_id'], ['staff_profiles.restaurant_id', 'staff_profiles.id'], name=op.f('fk_shifts_restaurant_id_staff_profile_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_shifts_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_shifts')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_shifts_restaurant_id_id'))
    )
    op.create_table('requests',
    sa.Column('staff_profile_id', sa.Integer(), nullable=False),
    sa.Column('shift_id', sa.Integer(), nullable=True),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('details', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("kind IN ('sick', 'time_off', 'swap', 'pay_advance')", name=op.f('ck_requests_kind')),
    sa.CheckConstraint("status IN ('pending', 'approved', 'denied')", name=op.f('ck_requests_status')),
    sa.ForeignKeyConstraint(['restaurant_id', 'shift_id'], ['shifts.restaurant_id', 'shifts.id'], name=op.f('fk_requests_restaurant_id_shift_id')),
    sa.ForeignKeyConstraint(['restaurant_id', 'staff_profile_id'], ['staff_profiles.restaurant_id', 'staff_profiles.id'], name=op.f('fk_requests_restaurant_id_staff_profile_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_requests_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_requests')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_requests_restaurant_id_id'))
    )


def downgrade():
    op.drop_table('requests')
    op.drop_table('shifts')
    op.drop_table('order_lines')
    op.drop_table('daily_sales')
    op.drop_table('bills')
    op.drop_table('staff_profiles')
    op.drop_table('recipe_lines')
    op.drop_table('price_history')
    op.drop_table('orders')
    op.drop_table('notifications')
    op.drop_table('menu_items')
    op.drop_table('inventory_counts')
    op.drop_table('audit_log')
    op.drop_table('users')
    op.drop_table('suppliers')
    op.drop_table('schedules')
    op.drop_table('recipes')
    op.drop_table('ingredients')
    op.drop_table('events')
    op.drop_table('dough_batches')
    op.drop_table('deals')
    op.drop_table('settings')
    op.drop_table('restaurants')
