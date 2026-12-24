import json
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select

from conftest import END_DATE
from fme.db import admin_session, make_engine
from fme.models import Base, Setting
from fme.ny_rules import RULES
from fme.seed import seed

CONFIG = Path(__file__).parent.parent / "alembic.ini"


def constraints(engine):
    """Everything `alembic check` doesn't compare on SQLite."""
    found = {}
    db = inspect(engine)
    for table in Base.metadata.tables:
        found[table] = (
            sorted((c["name"], c["sqltext"]) for c in db.get_check_constraints(table)),
            sorted((f["name"], f["constrained_columns"], f["referred_table"]) for f in db.get_foreign_keys(table)),
            sorted((u["name"], u["column_names"]) for u in db.get_unique_constraints(table)),
        )
    return found


def test_migration_matches_models(tmp_path):
    config = Config(CONFIG)
    command.upgrade(config, "head")
    command.check(config)  # fails if the models have changes with no migration

    migrated = make_engine()
    fresh = make_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    Base.metadata.create_all(fresh)
    assert constraints(migrated) == constraints(fresh)
    seed(migrated, END_DATE)
    with admin_session(migrated) as session:  # the migration's rules are the code's, and seeding adds no copies
        saved = [(row.key, row.effective_on, json.loads(row.value)) for row in session.scalars(select(Setting))]
    assert sorted(saved) == sorted((key, start, value) for key, (start, value) in RULES.items())

    command.downgrade(config, "base")
    assert set(inspect(migrated).get_table_names()) == {"alembic_version"}
