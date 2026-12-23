from logging.config import fileConfig

from alembic import context
from sqlalchemy.types import TypeDecorator

from fme.db import database_url, make_engine
from fme.models import Base

fileConfig(context.config.config_file_name, disable_existing_loggers=False)


def render_item(kind, item, autogen_context):
    """Write our custom types as plain ones, so old migrations don't need app code."""
    if kind == "type" and isinstance(item, TypeDecorator):
        return f"sa.{item.impl!r}"
    return False


options = dict(target_metadata=Base.metadata, render_as_batch=True, render_item=render_item)

if context.is_offline_mode():
    context.configure(url=database_url(), literal_binds=True, **options)
    with context.begin_transaction():
        context.run_migrations()
else:
    with make_engine().connect() as connection:
        context.configure(connection=connection, **options)
        with context.begin_transaction():
            context.run_migrations()
