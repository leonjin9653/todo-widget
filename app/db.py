"""Database connection. Nothing connects until the first query.

The engine is created on first use rather than at import, so the server
starts fast and /health never touches the database (Neon sleeps after
5 idle minutes; waking it every 10 minutes would use up the free hours).
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def normalize_url(url: str) -> str:
    """Some providers hand out postgres://; SQLAlchemy only accepts postgresql://."""
    if url.startswith("postgres://"):
        return "postgresql://" + url.removeprefix("postgres://")
    return url


def database_url(unpooled: bool = False) -> str:
    """DATABASE_URL for the app. Migrations prefer DATABASE_URL_UNPOOLED
    (Neon's direct connection), falling back to DATABASE_URL."""
    url = (unpooled and os.environ.get("DATABASE_URL_UNPOOLED")) or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set; see .env.example")
    return normalize_url(url)


@lru_cache(maxsize=1)  # create the engine once, on first call
def get_engine() -> Engine:
    # pool_pre_ping checks a pooled connection before reusing it, in case
    # Neon closed it while the database was asleep.
    return create_engine(database_url(), pool_pre_ping=True)


@contextmanager
def session_scope() -> Iterator[Session]:
    """A unit of work: commits if the block succeeds, rolls back if it raises.

        with session_scope() as s:
            s.add(Task(...))
    """
    session = sessionmaker(bind=get_engine())()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
