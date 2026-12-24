"""Shared test fixtures for database tests.

Tests use the separate `todo_test` database (created by docker-compose),
never the dev database. Start it first with `docker compose up -d`.
"""

import os

import pytest
from sqlalchemy import create_engine

from alembic import command
from alembic.config import Config

# Matches docker-compose.yml. CI overrides it with its own service container.
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://todo:todo@localhost:5433/todo_test"
)


def alembic_config() -> Config:
    cfg = Config(toml_file="pyproject.toml", ini_section="alembic")
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    return cfg


@pytest.fixture
def alembic_cfg() -> Config:
    return alembic_config()


@pytest.fixture(scope="session")
def migrated_engine():
    """Build the schema once per test run, using the real migrations."""
    cfg = alembic_config()
    command.downgrade(cfg, "base")  # start clean even if a past run crashed
    command.upgrade(cfg, "head")
    engine = create_engine(TEST_DATABASE_URL)
    yield engine
    engine.dispose()


@pytest.fixture
def conn(migrated_engine):
    """A connection inside a transaction that is rolled back after the test,
    so every test starts with empty tables."""
    with migrated_engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


@pytest.fixture
def session(conn):
    """An ORM session inside the test's rolled-back transaction. When code
    calls commit(), it only releases a savepoint, so nothing is kept."""
    from sqlalchemy.orm import Session

    with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
        yield s


@pytest.fixture
def anyio_backend():
    # anyio (installed with mcp) runs the async tests marked @pytest.mark.anyio.
    return "asyncio"


@pytest.fixture
def clean_db(migrated_engine, monkeypatch):
    """For tests that go through app/db.py (like the MCP tools), which commit
    for real: point the app at the test database and empty it before and after."""
    from sqlalchemy import text

    from app import db

    def truncate():
        with migrated_engine.begin() as c:
            # TRUNCATE empties tables fast; RESTART IDENTITY resets ids to 1.
            c.execute(text("TRUNCATE day_tasks, days, completions, tasks RESTART IDENTITY"))

    monkeypatch.setenv("DATABASE_URL", migrated_engine.url.render_as_string(hide_password=False))
    db.get_engine.cache_clear()  # make the app pick up the test URL
    truncate()
    yield
    truncate()
    db.get_engine().dispose()
    db.get_engine.cache_clear()
