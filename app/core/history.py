"""Day history: the day streak and the weekly summary.

A day is **complete** when every task on its list was done. A day with
nothing on the list is skipped: it neither adds to nor breaks the streak.

To judge past days fairly we record each day's list (tables `days` and
`day_tasks`). Recording is lazy, with no job at 3 AM. Every tool call
(see app/mcp_tools.py run()) does:

    1. fill_gaps(s, today)    record finished days that have no row yet
    2. ...the tool's own work...
    3. record_today(s, today) rewrite today's row from today's live list

Why step 1 is exact even though it uses the *current* schedules: every
change to tasks goes through a tool, and every tool fills the gaps before
making its change. So nothing can have changed since those days ended.
"""

from collections.abc import Iterable
from datetime import date, timedelta
from typing import Literal, NamedTuple, TypedDict

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.dates import weekday_code
from app.models import Day, DayTask, Task

USER_ID = 1


# --- Recording ---------------------------------------------------------------


def _day_list(s: Session, day: date) -> list[dict]:
    # Imported here to avoid a circular import (tasks.py imports this module).
    from app.core.tasks import get_today

    return get_today(s, day)["tasks"]


def _write_day(s: Session, day: date, items: list[dict], overwrite: bool) -> None:
    scheduled, done = len(items), sum(1 for i in items if i["done"])
    stmt = insert(Day).values(user_id=USER_ID, date=day, scheduled=scheduled, done=done)
    if overwrite:
        # INSERT ... ON CONFLICT (user_id, date) DO UPDATE SET scheduled = ..., done = ...
        # "Upsert": insert the row, or update it if it already exists.
        s.execute(stmt.on_conflict_do_update(
            index_elements=["user_id", "date"], set_={"scheduled": scheduled, "done": done},
        ))
        # Replace the day's task rows (only this user's tasks).
        user_task_ids = select(Task.id).where(Task.user_id == USER_ID)
        s.execute(delete(DayTask).where(DayTask.date == day, DayTask.task_id.in_(user_task_ids)))
    else:
        # A finished day is written once. If another request got there first,
        # its row stands and we skip the task rows too.
        if s.execute(stmt.on_conflict_do_nothing().returning(Day.date)).first() is None:
            return
    if items:
        s.execute(
            insert(DayTask)
            .values([{"date": day, "task_id": i["id"], "done": i["done"]} for i in items])
            .on_conflict_do_nothing()
        )


def last_recorded_day(s: Session) -> date | None:
    """SELECT max(date) FROM days WHERE user_id = 1"""
    return s.scalar(select(func.max(Day.date)).where(Day.user_id == USER_ID))


def fill_gaps(s: Session, today: date) -> None:
    """Record every finished day since the last recorded one.

    No rows at all means tracking hasn't started: counting begins with the
    first recorded day (launch), so there's nothing to fill.
    """
    last = last_recorded_day(s)
    if last is None:
        return
    day = last + timedelta(days=1)
    while day < today:
        _write_day(s, day, _day_list(s, day), overwrite=False)
        day += timedelta(days=1)


def record_today(s: Session, today: date) -> None:
    """Rewrite today's row from today's live list. Today stays editable until 3 AM."""
    _write_day(s, today, _day_list(s, today), overwrite=True)


# --- Streak ------------------------------------------------------------------


class DayRow(NamedTuple):
    date: date
    scheduled: int
    done: int


class Streak(TypedDict):
    current: int  # complete days in a row, up to today
    best: int  # longest run ever
    today_complete: bool  # everything on today's list is done (and the list isn't empty)


def _complete(row: DayRow) -> bool:
    return row.scheduled > 0 and row.done == row.scheduled


def compute_streak(rows: Iterable[DayRow], today: date) -> Streak:
    """Pure function (no database), so it's easy to test.

    Rules: empty days (scheduled = 0) are skipped. An unfinished *today*
    doesn't break the streak; it's still in progress. Any other unfinished
    day breaks it.
    """
    rows = sorted(rows, key=lambda r: r.date)

    best = run = 0
    for r in rows:
        if r.scheduled == 0:
            continue  # empty day: skip
        if _complete(r):
            run += 1
            best = max(best, run)
        elif r.date != today:
            run = 0  # a missed day ends the run

    current = 0
    for r in reversed(rows):
        if r.scheduled == 0 or (r.date == today and not _complete(r)):
            continue
        if not _complete(r):
            break
        current += 1

    today_row = next((r for r in rows if r.date == today), None)
    return {
        "current": current,
        "best": max(best, current),
        "today_complete": bool(today_row and _complete(today_row)),
    }


def get_streak(s: Session, today: date) -> Streak:
    """SELECT date, scheduled, done FROM days WHERE user_id = 1 AND date <= :today"""
    record_today(s, today)  # make sure today's row reflects the live list
    rows = s.execute(
        select(Day.date, Day.scheduled, Day.done).where(Day.user_id == USER_ID, Day.date <= today)
    )
    return compute_streak((DayRow(*r) for r in rows), today)


# --- Weekly summary ----------------------------------------------------------


class SummaryDay(TypedDict):
    date: str
    weekday: str
    tracked: bool  # false = before streak tracking started
    scheduled: int
    done: int
    complete: bool


class SummaryTask(TypedDict):
    id: int
    title: str
    kind: str
    on_list: int  # days it was on the list this week
    done: int


class SummaryTotals(TypedDict):
    complete_days: int
    counted_days: int  # tracked days with at least one task
    tasks_done: int
    tasks_scheduled: int


class WeekSummary(TypedDict):
    week_start: str
    week_end: str
    days: list[SummaryDay]
    tasks: list[SummaryTask]
    totals: SummaryTotals


def week_bounds(today: date, week: Literal["this", "last"]) -> tuple[date, date]:
    """Monday..Sunday of this or last week. date.weekday() is 0 for Monday."""
    monday = today - timedelta(days=today.weekday())
    if week == "last":
        monday -= timedelta(days=7)
    return monday, monday + timedelta(days=6)


def week_summary(s: Session, today: date, week: Literal["this", "last"] = "this") -> WeekSummary:
    start, end = week_bounds(today, week)
    last_day = min(end, today)  # "this" week stops at today
    record_today(s, today)

    rows = {
        r.date: r
        for r in s.execute(
            select(Day.date, Day.scheduled, Day.done)
            .where(Day.user_id == USER_ID, Day.date.between(start, last_day))
        )
    }
    days: list[SummaryDay] = []
    day = start
    while day <= last_day:
        r = rows.get(day)
        days.append({
            "date": day.isoformat(),
            "weekday": weekday_code(day),
            "tracked": r is not None,
            "scheduled": r.scheduled if r else 0,
            "done": r.done if r else 0,
            "complete": bool(r and _complete(DayRow(*r))),
        })
        day += timedelta(days=1)

    # SELECT dt.task_id, t.title, t.kind, count(*) AS on_list,
    #        count(*) FILTER (WHERE dt.done) AS done
    # FROM day_tasks dt JOIN tasks t ON t.id = dt.task_id
    # WHERE t.user_id = 1 AND dt.date BETWEEN :start AND :last_day
    # GROUP BY dt.task_id, t.title, t.kind
    # ORDER BY done DESC, on_list DESC, t.title
    done_count = func.count().filter(DayTask.done)
    per_task = s.execute(
        select(Task.id, Task.title, Task.kind, func.count().label("on_list"), done_count.label("done"))
        .join(Task, Task.id == DayTask.task_id)
        .where(Task.user_id == USER_ID, DayTask.date.between(start, last_day))
        .group_by(Task.id, Task.title, Task.kind)
        .order_by(done_count.desc(), func.count().desc(), Task.title)
    )
    tasks: list[SummaryTask] = [
        {"id": r.id, "title": r.title, "kind": r.kind, "on_list": r.on_list, "done": r.done}
        for r in per_task
    ]

    counted = [d for d in days if d["tracked"] and d["scheduled"] > 0]
    return {
        "week_start": start.isoformat(),
        "week_end": end.isoformat(),
        "days": days,
        "tasks": tasks,
        "totals": {
            "complete_days": sum(d["complete"] for d in counted),
            "counted_days": len(counted),
            "tasks_done": sum(d["done"] for d in counted),
            "tasks_scheduled": sum(d["scheduled"] for d in counted),
        },
    }
