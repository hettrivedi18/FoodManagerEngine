"""staff

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-23 19:55:42.175100
"""
import json
from datetime import date

from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

# A copy of RULES in fme/ny_rules.py as it was then. New rates get a new migration.
NY_RULES = [
    ('ny_minimum_wage', date(2026, 1, 1),
     {'upstate': '16.00', 'downstate': '17.00'}),
    ('ny_overtime', date(2021, 1, 1),
     {'after_hours': 40, 'rate': '1.5'}),
    ('ny_spread', date(2021, 1, 1),
     {'over_hours': 10, 'extra_hours': 1}),
    ('ny_call_in', date(2021, 1, 1),
     {'hours': [3, 6, 8]}),
    ('ny_meals', date(2021, 1, 1),
     {'over_hours': 6, 'noon': 30, 'late': 45, 'evening': 20}),
    ('ny_sick_leave', date(2021, 1, 1),
     {'per_hours': 30, 'cap': 40, 'large_cap': 56, 'large_from': 100, 'paid_from': 5}),
    ('ny_minors', date(2021, 1, 1),
     {'days': 6, 'earliest': 6, 'school_night': 22, 'school': {'weekday': 4, 'weekend': 8, 'week': 28}, 'no_school': {'weekday': 8, 'weekend': 8, 'week': 48}}),
]
settings = sa.table('settings', sa.column('key', sa.String), sa.column('value', sa.Text),
                    sa.column('effective_on', sa.Date))


def upgrade():
    op.create_table('availability',
    sa.Column('staff_profile_id', sa.Integer(), nullable=False),
    sa.Column('weekday', sa.Integer(), nullable=False),
    sa.Column('starts', sa.Time(), nullable=True),
    sa.Column('ends', sa.Time(), nullable=True),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.CheckConstraint('weekday BETWEEN 0 AND 6', name=op.f('ck_availability_weekday')),
    sa.ForeignKeyConstraint(['restaurant_id', 'staff_profile_id'], ['staff_profiles.restaurant_id', 'staff_profiles.id'], name=op.f('fk_availability_restaurant_id_staff_profile_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_availability_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_availability')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_availability_restaurant_id_id')),
    sa.UniqueConstraint('staff_profile_id', 'weekday', name=op.f('uq_availability_staff_profile_id_weekday'))
    )
    op.create_table('documents',
    sa.Column('staff_profile_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('content_type', sa.String(length=40), nullable=False),
    sa.Column('content', sa.LargeBinary(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('restaurant_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['restaurant_id', 'staff_profile_id'], ['staff_profiles.restaurant_id', 'staff_profiles.id'], name=op.f('fk_documents_restaurant_id_staff_profile_id')),
    sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_documents_restaurant_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_documents')),
    sa.UniqueConstraint('restaurant_id', 'id', name=op.f('uq_documents_restaurant_id_id'))
    )
    with op.batch_alter_table('requests', schema=None) as batch_op:
        batch_op.add_column(sa.Column('starts_on', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('ends_on', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('amount_cents', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('sick_minutes', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('coworker_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('agreed_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('decided_by_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('decided_at', sa.DateTime(), nullable=True))
        batch_op.create_foreign_key(batch_op.f('fk_requests_restaurant_id_decided_by_id'), 'users', ['restaurant_id', 'decided_by_id'], ['restaurant_id', 'id'])
        batch_op.create_foreign_key(batch_op.f('fk_requests_restaurant_id_coworker_id'), 'staff_profiles', ['restaurant_id', 'coworker_id'], ['restaurant_id', 'id'])

    with op.batch_alter_table('schedules', schema=None) as batch_op:
        batch_op.add_column(sa.Column('school_out', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('published_at', sa.DateTime(), nullable=True))

    with op.batch_alter_table('shifts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('called_out_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('break_minutes', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('sent_home_at', sa.DateTime(), nullable=True))
        batch_op.create_foreign_key(batch_op.f('fk_shifts_restaurant_id_called_out_id'), 'staff_profiles', ['restaurant_id', 'called_out_id'], ['restaurant_id', 'id'])

    with op.batch_alter_table('staff_profiles', schema=None) as batch_op:
        batch_op.add_column(sa.Column('minor', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.alter_column('hourly_wage_cents',
               existing_type=sa.INTEGER(),
               nullable=True)


    op.bulk_insert(settings, [
        {'key': key, 'effective_on': start, 'value': json.dumps(value)} for key, start, value in NY_RULES])


def downgrade():
    op.execute(settings.delete().where(settings.c.key.in_([key for key, *_ in NY_RULES])))
    # Shifts and requests start in this version, and their rows would block rebuilding staff_profiles.
    op.execute("DELETE FROM requests")
    op.execute("DELETE FROM shifts")
    op.execute("UPDATE staff_profiles SET hourly_wage_cents = 0 WHERE hourly_wage_cents IS NULL")
    op.drop_table('documents')
    op.drop_table('availability')
    with op.batch_alter_table('staff_profiles', schema=None) as batch_op:
        batch_op.alter_column('hourly_wage_cents',
               existing_type=sa.INTEGER(),
               nullable=False)
        batch_op.drop_column('minor')

    with op.batch_alter_table('shifts', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_shifts_restaurant_id_called_out_id'), type_='foreignkey')
        batch_op.drop_column('sent_home_at')
        batch_op.drop_column('break_minutes')
        batch_op.drop_column('called_out_id')

    with op.batch_alter_table('schedules', schema=None) as batch_op:
        batch_op.drop_column('published_at')
        batch_op.drop_column('school_out')

    with op.batch_alter_table('requests', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_requests_restaurant_id_coworker_id'), type_='foreignkey')
        batch_op.drop_constraint(batch_op.f('fk_requests_restaurant_id_decided_by_id'), type_='foreignkey')
        batch_op.drop_column('decided_at')
        batch_op.drop_column('decided_by_id')
        batch_op.drop_column('agreed_at')
        batch_op.drop_column('coworker_id')
        batch_op.drop_column('sick_minutes')
        batch_op.drop_column('amount_cents')
        batch_op.drop_column('ends_on')
        batch_op.drop_column('starts_on')
