"""Database connection and per-restaurant sessions.

Use shop_session() for all app code. It only sees one restaurant's rows and
refuses anything it can't filter. admin_session() is unfiltered and is only for
work that spans restaurants, such as creating one.
"""
import os
from pathlib import Path

from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import Session, with_loader_criteria

from fme.models import Restaurant, ShopOwned

DEFAULT_URL = f"sqlite:///{Path(__file__).resolve().parent.parent / 'pizzo.db'}"


class ScopeError(Exception):
    """An operation would reach outside the session's restaurant."""


def database_url():
    return os.environ.get("PIZZO_DB_URL", DEFAULT_URL)


def make_engine(url=None, **options):
    engine = create_engine(url or database_url(), **options)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def enforce_foreign_keys(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")  # off by default in SQLite
    return engine


class ShopSession(Session):
    def __init__(self, bind, restaurant_id):
        if type(restaurant_id) is not int:
            raise ScopeError("A shop session needs a restaurant id")
        super().__init__(bind)
        self.restaurant_id = restaurant_id

    # The legacy bulk methods skip the checks below.
    def _no_bulk(self, *args, **kwargs):
        raise ScopeError("Bulk methods skip restaurant checks; use add_all()")

    bulk_save_objects = bulk_insert_mappings = bulk_update_mappings = _no_bulk


def shop_session(bind, restaurant_id):
    return ShopSession(bind, restaurant_id)


def admin_session(bind):
    return Session(bind)


@event.listens_for(ShopSession, "do_orm_execute")
def _filter_by_restaurant(state):
    statement = state.statement
    if not state.is_orm_statement or not (state.is_select or state.is_update or state.is_delete):
        raise ScopeError("Only ORM selects, updates and deletes can be filtered by restaurant")
    if state.is_update:
        if isinstance(state.parameters, (list, tuple)):
            raise ScopeError("Bulk updates by primary key can't be filtered by restaurant")
        changed = set(statement.compile().params) | set(state.parameters or {})
        if "restaurant_id" in changed:
            raise ScopeError("A row can't move to another restaurant")
    if not state.is_select and not issubclass(state.bind_mapper.class_, ShopOwned):
        raise ScopeError("A shop session can't change shared tables")

    restaurant_id = state.session.restaurant_id
    state.statement = statement.options(
        with_loader_criteria(
            ShopOwned, lambda cls: cls.restaurant_id == restaurant_id, include_aliases=True
        ),
        with_loader_criteria(Restaurant, Restaurant.id == restaurant_id, include_aliases=True),
    )


@event.listens_for(ShopSession, "before_flush")
def _check_writes(session, _context, _instances):
    new = session.new  # looked up once: SQLAlchemy builds the set again on every use, slow for a big upload
    for row in [*new, *session.dirty, *session.deleted]:
        if not isinstance(row, ShopOwned):
            raise ScopeError("A shop session can't change shared tables")
        if row in new:
            if row.restaurant_id is None:
                row.restaurant_id = session.restaurant_id
        elif inspect(row).attrs.restaurant_id.history.has_changes():
            raise ScopeError("A row can't move to another restaurant")
        if row.restaurant_id != session.restaurant_id:
            raise ScopeError(f"This {type(row).__name__} belongs to another restaurant")
