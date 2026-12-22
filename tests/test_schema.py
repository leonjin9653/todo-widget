"""The database's own rules (CHECK, UNIQUE, PRIMARY KEY, FOREIGN KEY).

Plain SQL on purpose: this is exactly what the database accepts or rejects,
no matter what Python code sits in front of it.
"""

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from alembic import command


def insert_task(conn, **fields):
    """INSERT INTO tasks (...) VALUES (...) RETURNING id"""
    cols = ", ".join(fields)
    params = ", ".join(f":{k}" for k in fields)
    return conn.execute(
        text(f"INSERT INTO tasks ({cols}) VALUES ({params}) RETURNING id"), fields
    ).scalar_one()


def recurring(**overrides):
    return {"title": "Gym", "kind": "recurring", "repeat_days": "mon,wed,fri"} | overrides


def one_off(**overrides):
    return {"title": "Dentist", "kind": "one_off", "due_date": "2026-12-23"} | overrides


def assert_rejected(conn, **fields):
    # A SAVEPOINT lets the transaction continue after the expected error.
    with pytest.raises(IntegrityError), conn.begin_nested():
        insert_task(conn, **fields)


def test_valid_tasks_get_defaults(conn):
    task_id = insert_task(conn, **recurring())
    row = conn.execute(
        text("SELECT user_id, source, archived, created_at FROM tasks WHERE id = :id"),
        {"id": task_id},
    ).one()
    assert (row.user_id, row.source, row.archived) == (1, "manual", False)
    assert row.created_at is not None
    insert_task(conn, **one_off())


def test_recurring_needs_days_and_no_date(conn):
    assert_rejected(conn, **recurring(repeat_days=None))
    assert_rejected(conn, **recurring(due_date="2026-12-23"))


def test_one_off_needs_date_and_no_days(conn):
    assert_rejected(conn, **one_off(due_date=None))
    assert_rejected(conn, **one_off(repeat_days="mon"))


def test_blank_title_rejected(conn):
    assert_rejected(conn, **recurring(title="   "))


def test_unknown_kind_and_source_rejected(conn):
    assert_rejected(conn, **recurring(kind="weekly"))
    assert_rejected(conn, **recurring(source="email"))


def test_external_id_unique_per_user_but_nulls_allowed(conn):
    insert_task(conn, **one_off(external_id="gcal-123", source="calendar"))
    assert_rejected(conn, **one_off(external_id="gcal-123", source="calendar"))
    # Two tasks with no external_id are fine: NULLs never collide.
    insert_task(conn, **recurring())
    insert_task(conn, **recurring(title="Read"))


def test_one_completion_per_task_per_day(conn):
    task_id = insert_task(conn, **recurring())
    complete = text("INSERT INTO completions (task_id, date) VALUES (:t, :d)")
    conn.execute(complete, {"t": task_id, "d": "2026-12-21"})
    conn.execute(complete, {"t": task_id, "d": "2026-12-22"})  # next day: fine
    with pytest.raises(IntegrityError), conn.begin_nested():
        conn.execute(complete, {"t": task_id, "d": "2026-12-21"})


def test_completion_needs_existing_task(conn):
    with pytest.raises(IntegrityError), conn.begin_nested():
        conn.execute(text("INSERT INTO completions (task_id, date) VALUES (999999, '2026-12-21')"))


def test_migrations_down_and_up(migrated_engine, alembic_cfg):
    cfg = alembic_cfg
    command.downgrade(cfg, "base")
    assert "tasks" not in inspect(migrated_engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"tasks", "completions"} <= set(inspect(migrated_engine).get_table_names())


def test_models_match_migrations(migrated_engine, alembic_cfg):
    # Fails if app/models.py changed without a new migration.
    # Fix: uv run alembic revision --autogenerate -m "describe the change"
    command.check(alembic_cfg)


def test_orm_round_trip(migrated_engine, monkeypatch):
    """Save and read back through app/db.py, the way the app will."""
    from datetime import date

    from sqlalchemy import delete, select

    from app import db
    from app.models import Completion, Task

    monkeypatch.setenv("DATABASE_URL", migrated_engine.url.render_as_string(hide_password=False))
    db.get_engine.cache_clear()  # pick up the test URL
    try:
        with db.session_scope() as s:
            task = Task(title="Gym", kind="recurring", repeat_days="mon,wed,fri")
            s.add(task)
            s.flush()  # sends the INSERT so the database assigns task.id
            s.add(Completion(task_id=task.id, date=date(2026, 12, 21)))
            task_id = task.id
        with db.session_scope() as s:
            saved = s.get(Task, task_id)
            assert (saved.user_id, saved.source, saved.archived) == (1, "manual", False)
            assert s.scalars(select(Completion.date).where(Completion.task_id == task_id)).all() == [
                date(2026, 12, 21)
            ]
            # Clean up: this test commits for real, unlike the rolled-back ones.
            s.execute(delete(Completion).where(Completion.task_id == task_id))
            s.execute(delete(Task).where(Task.id == task_id))
    finally:
        db.get_engine().dispose()
        db.get_engine.cache_clear()
