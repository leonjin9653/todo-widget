"""Database tables as Python classes (SQLAlchemy ORM).

Two tables, because "done" is not a property of a task: a task is done
*on a given day*. `tasks` says what the tasks are; `completions` records
what happened. Rules live in the database too (CHECK / UNIQUE / foreign
keys), so even buggy code can't save bad data.
"""

from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Identity,
    MetaData,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Predictable constraint names (e.g. "ck_tasks_kind") so later migrations
# can find and change them by name.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s_%(column_1_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


TIMESTAMPTZ = TIMESTAMP(timezone=True)


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(server_default="1")
    title: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)  # 'recurring' | 'one_off'
    repeat_days: Mapped[str | None] = mapped_column(Text)  # 'mon,wed,fri'
    due_date: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(Text, server_default="manual")
    external_id: Mapped[str | None] = mapped_column(Text)
    archived: Mapped[bool] = mapped_column(server_default="false")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMPTZ, server_default=func.now())

    __table_args__ = (
        CheckConstraint("length(trim(title)) > 0", name="title_not_blank"),
        CheckConstraint("kind IN ('recurring', 'one_off')", name="kind_valid"),
        CheckConstraint("source IN ('manual', 'duet', 'calendar')", name="source_valid"),
        # A recurring task has days and no date; a one-off has a date and no days.
        CheckConstraint(
            "(kind = 'recurring' AND repeat_days IS NOT NULL AND due_date IS NULL)"
            " OR (kind = 'one_off' AND due_date IS NOT NULL AND repeat_days IS NULL)",
            name="kind_fields",
        ),
        # Stops importing the same calendar event twice. NULLs never collide,
        # so tasks without an external_id are unaffected.
        UniqueConstraint("user_id", "external_id"),
    )


class Completion(Base):
    """One row = "task X was done on logical day D". Unchecking deletes it."""

    __tablename__ = "completions"

    # No user_id here: the task already has one (join through task_id).
    # No ON DELETE CASCADE: tasks are archived, never deleted.
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), primary_key=True)
    # The primary key (task_id, date) also means "one check per task per day".
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    completed_at: Mapped[datetime] = mapped_column(TIMESTAMPTZ, server_default=func.now())


# --- Day history (for the day streak and weekly summary) --------------------
# "Was last Tuesday complete?" needs last Tuesday's list as it stood when the
# day ended. Schedules change, so it can't be rebuilt later: we record it.
# app/core/history.py writes these rows; nothing else should.


class Day(Base):
    """One row per tracked logical day: how many tasks were on the list and
    how many were done. A summary of day_tasks, kept so streaks are a simple
    query (storing a derived fact on purpose = denormalization)."""

    __tablename__ = "days"

    user_id: Mapped[int] = mapped_column(primary_key=True, server_default="1")
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    scheduled: Mapped[int]
    done: Mapped[int]

    __table_args__ = (CheckConstraint("done BETWEEN 0 AND scheduled", name="done_within_scheduled"),)


class DayTask(Base):
    """Which tasks were on a day's list, and whether each was done."""

    __tablename__ = "day_tasks"

    date: Mapped[date] = mapped_column(Date, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), primary_key=True)
    done: Mapped[bool]
