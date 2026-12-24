"""Day history: the streak rules, lazy recording, and the weekly summary.

Fixed dates: Mon 2026-12-14 ... Sun 2026-12-20, Mon 2026-12-21 ... Sun 2026-12-27.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.core import history as h
from app.core import tasks as t
from app.models import Day, DayTask

D = lambda day: date(2026, 12, day)  # noqa: E731
row = h.DayRow


# --- compute_streak (pure: no database) -------------------------------------


def streak(rows, today):
    return h.compute_streak(rows, today)


def test_no_rows():
    assert streak([], D(21)) == {"current": 0, "best": 0, "today_complete": False}


def test_complete_days_in_a_row():
    rows = [row(D(18), 2, 2), row(D(19), 1, 1), row(D(20), 3, 3)]
    assert streak(rows, D(21))["current"] == 3


def test_empty_day_is_skipped():
    # Sat has nothing on the list: neither adds nor breaks.
    rows = [row(D(18), 2, 2), row(D(19), 0, 0), row(D(20), 1, 1)]
    assert streak(rows, D(21))["current"] == 2


def test_missed_day_breaks_it():
    rows = [row(D(17), 1, 1), row(D(18), 2, 1), row(D(19), 1, 1), row(D(20), 1, 1)]
    s = streak(rows, D(21))
    assert s["current"] == 2
    assert s["best"] == 2


def test_unfinished_today_doesnt_break_it():
    rows = [row(D(19), 1, 1), row(D(20), 1, 1), row(D(21), 3, 1)]
    assert streak(rows, D(21)) == {"current": 2, "best": 2, "today_complete": False}


def test_finished_today_adds_one():
    rows = [row(D(19), 1, 1), row(D(20), 1, 1), row(D(21), 3, 3)]
    assert streak(rows, D(21)) == {"current": 3, "best": 3, "today_complete": True}


def test_best_survives_a_break():
    rows = [row(D(14), 1, 1), row(D(15), 1, 1), row(D(16), 1, 1), row(D(17), 1, 0), row(D(18), 1, 1)]
    assert streak(rows, D(21)) == {"current": 1, "best": 3, "today_complete": False}


def test_empty_today_is_not_complete():
    rows = [row(D(20), 1, 1), row(D(21), 0, 0)]
    assert streak(rows, D(21)) == {"current": 1, "best": 1, "today_complete": False}


# --- Recording (database) ----------------------------------------------------


def days_table(session):
    return {r.date: (r.scheduled, r.done) for r in session.execute(select(Day.date, Day.scheduled, Day.done))}


def tick(session, today):
    """What every tool call does around its work (see mcp_tools.run)."""
    h.fill_gaps(session, today)
    h.record_today(session, today)


def daily(session, title="Read", today=D(14)):
    return t.add_task(session, title, "recurring", today, repeat_days="mon,tue,wed,thu,fri,sat,sun")


def test_first_call_records_only_today(session):
    daily(session, today=D(21))
    tick(session, D(21))
    assert days_table(session) == {D(21): (1, 0)}


def test_gap_days_are_filled_on_next_call(session):
    task = daily(session, today=D(14))
    tick(session, D(14))
    t.complete_task(session, task["id"], D(14))
    tick(session, D(14))
    # No calls on the 15th-17th; the next call (18th) fills them: 1 scheduled, 0 done.
    tick(session, D(18))
    assert days_table(session) == {
        D(14): (1, 1), D(15): (1, 0), D(16): (1, 0), D(17): (1, 0), D(18): (1, 0),
    }


def test_edits_after_a_gap_dont_rewrite_the_gap(session):
    task = daily(session, today=D(14))
    tick(session, D(14))
    # Days later, the first call fills the gap *before* the edit (archive)...
    h.fill_gaps(session, D(18))
    t.archive_task(session, task["id"])
    h.record_today(session, D(18))
    # ...so the 15th-17th still show the task that really was on the list.
    table = days_table(session)
    assert table[D(16)] == (1, 0)
    assert table[D(18)] == (0, 0)  # archived today: off today's list


def test_moving_an_unfinished_task_can_complete_today(session):
    done_task = daily(session, "Gym", today=D(21))
    later = t.add_task(session, "Essay", "one_off", D(21), due_date=D(21))
    t.complete_task(session, done_task["id"], D(21))
    tick(session, D(21))
    assert days_table(session)[D(21)] == (2, 1)
    # Push the essay to tomorrow: today's list is now all done.
    t.update_task(session, later["id"], D(21), due_date=D(22))
    tick(session, D(21))
    assert days_table(session)[D(21)] == (1, 1)
    assert h.get_streak(session, D(21))["today_complete"] is True


def test_past_days_are_frozen(session):
    task = daily(session, today=D(20))
    tick(session, D(20))
    t.complete_task(session, task["id"], D(20))
    tick(session, D(20))
    tick(session, D(21))
    # Later edits change today and the future, never the 20th.
    t.update_task(session, task["id"], D(21), repeat_days="mon")
    tick(session, D(21))
    assert days_table(session)[D(20)] == (1, 1)
    tasks_on_20th = session.scalars(select(DayTask.task_id).where(DayTask.date == D(20))).all()
    assert tasks_on_20th == [task["id"]]


def test_streak_end_to_end(session):
    task = daily(session, today=D(18))
    for day in (18, 19, 20):
        tick(session, D(day))
        t.complete_task(session, task["id"], D(day))
        tick(session, D(day))
    tick(session, D(21))
    assert h.get_streak(session, D(21)) == {"current": 3, "best": 3, "today_complete": False}


# --- Weekly summary ----------------------------------------------------------


@pytest.mark.parametrize(
    "today, week, expected",
    [
        (D(21), "this", (D(21), D(27))),  # Monday
        (D(27), "this", (D(21), D(27))),  # Sunday belongs to the week that started Monday
        (D(23), "last", (D(14), D(20))),
    ],
)
def test_week_bounds(today, week, expected):
    assert h.week_bounds(today, week) == expected


def test_week_summary(session):
    gym = t.add_task(session, "Gym", "recurring", D(14), repeat_days="mon,wed")
    read = daily(session, "Read", today=D(14))
    tick(session, D(21))  # Monday: tracking starts
    t.complete_task(session, gym["id"], D(21))
    t.complete_task(session, read["id"], D(21))
    tick(session, D(21))
    tick(session, D(22))  # Tuesday: Read only, not done
    tick(session, D(23))  # Wednesday: Gym + Read
    t.complete_task(session, read["id"], D(23))
    t.archive_task(session, gym["id"])  # Gym archived before doing it
    tick(session, D(23))

    summary = h.week_summary(session, D(23), "this")
    assert (summary["week_start"], summary["week_end"]) == ("2026-12-21", "2026-12-27")
    assert [d["date"] for d in summary["days"]] == ["2026-12-21", "2026-12-22", "2026-12-23"]
    assert [(d["scheduled"], d["done"], d["complete"]) for d in summary["days"]] == [
        (2, 2, True), (1, 0, False), (1, 1, True),  # Wed complete: Gym was archived off the list
    ]
    per_task = {x["title"]: (x["on_list"], x["done"]) for x in summary["tasks"]}
    assert per_task == {"Read": (3, 2), "Gym": (1, 1)}  # archived Gym still listed
    assert summary["totals"] == {
        "complete_days": 2, "counted_days": 3, "tasks_done": 3, "tasks_scheduled": 4,
    }


def test_untracked_days_are_flagged(session):
    daily(session, today=D(14))
    tick(session, D(23))  # tracking starts on Wednesday
    days = h.week_summary(session, D(23), "this")["days"]
    assert [d["tracked"] for d in days] == [False, False, True]
    last_week = h.week_summary(session, D(23), "last")
    assert len(last_week["days"]) == 7 and not any(d["tracked"] for d in last_week["days"])
    assert last_week["totals"]["counted_days"] == 0
