"""Alembic's entry point: how to connect, and which models to compare against.

The URL comes from the environment (DATABASE_URL_UNPOOLED, else DATABASE_URL),
never from alembic.ini, so no password lives in a file. Tests can pass a URL
with `config.set_main_option("sqlalchemy.url", ...)`.
"""

from logging.config import fileConfig

from sqlalchemy import create_engine, pool

from alembic import context
from app.db import database_url, normalize_url
from app.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Autogenerate compares the database against these tables.
target_metadata = Base.metadata


def get_url() -> str:
    # Migrations use Neon's direct (unpooled) connection when available.
    return normalize_url(config.get_main_option("sqlalchemy.url") or database_url(unpooled=True))


def run_migrations_offline() -> None:
    """`alembic upgrade head --sql`: print the SQL instead of running it."""
    context.configure(
        url=get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # NullPool: open one connection, use it, close it. No pool to keep around.
    engine = create_engine(get_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
