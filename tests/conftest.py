from datetime import date

import pytest

from fme.db import make_engine
from fme.models import Base
from fme.seed import seed

END_DATE = date(2026, 12, 22)


@pytest.fixture(autouse=True)
def temporary_database(tmp_path, monkeypatch):
    """Point everything at a throwaway file, so tests never touch real data."""
    monkeypatch.setenv("PIZZO_DB_URL", f"sqlite:///{tmp_path / 'test.db'}")


@pytest.fixture
def engine():
    engine = make_engine()
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def pizzo(engine):
    """Id of a freshly seeded Pizzo."""
    return seed(engine, END_DATE)
