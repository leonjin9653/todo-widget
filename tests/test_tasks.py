"""Business rules in app/core/tasks.py, run against real Postgres.

Dates are fixed so the tests don't depend on when they run:
Mon 2026-12-21, Tue 2026-12-22, Wed 2026-12-23.
"""

from datetime import date, datetime

import pytest
from sqlalchemy import func, select

from app.core import tasks as t
from app.core.dates import TIMEZONE, logical_today
from app.core.errors import TaskError
from app.models import Completion

MON, TUE, WED = date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23)


def gym(session, today=MON):
    return t.add_task(session, "Gym", "recurring", today, repeat_days="mon,wed,fri")


def dentist(session, today=MON, due=TUE):
    return t.add_task(session, "Dentist", "one_off", today, due_date=due)


def titles(today_list):
    return [x["title"] for x in today_list["tasks"]]


# --- get_today ---------------------------------------------------------------


def test_recurring_shows_only_on_its_days(session):
    gym(session)
    assert titles(t.get_today(session, MON)) == ["Gym"]
    assert titles(t.get_today(session, TUE)) == []
    assert titles(t.get_today(session, WED)) == ["Gym"]


def test_one_off_shows_only_on_due_date(session):
    dentist(session)
    assert titles(t.get_today(session, MON)) == []
    assert titles(t.get_today(session, TUE)) == ["Dentist"]
    assert titles(t.get_today(session, WED)) == []  # missed stays missed


def test_today_list_shape_and_order(session):
    d = dentist(session, due=MON)
    g = gym(session)
    result = t.get_today(session, MON)
    assert result["date"] == "2026-12-21" and result["weekday"] == "mon"
    # Recurring first, then one-offs.
    assert result["tasks"] == [
        {"id": g["id"], "title": "Gym", "kind": "recurring", "done": False},
        {"id": d["id"], "title": "Dentist", "kind": "one_off", "done": False},
    ]


def test_archived_tasks_are_hidden(session):
    g = gym(session)
    t.archive_task(session, g["id"])
    assert t.get_today(session, MON)["tasks"] == []
    assert t.list_tasks(session) == []


def test_day_code_match_is_whole_word(session):
    # 'mon' must not match inside other text; stored days are normalized.
    t.add_task(session, "Weekend", "recurring", MON, repeat_days="sat,sun")
    assert titles(t.get_today(session, MON)) == []


def test_3am_rule_wired_in(session):
    gym(session)
    # 2:30 AM on Tuesday is still Monday's logical day, so Gym shows.
    today = logical_today(datetime(2026, 12, 22, 2, 30, tzinfo=TIMEZONE))
    assert today == MON
    assert titles(t.get_today(session, today)) == ["Gym"]


# --- complete / uncomplete ---------------------------------------------------


def count_completions(session, task_id):
    return session.scalar(select(func.count()).where(Completion.task_id == task_id))


def test_complete_marks_done_and_is_idempotent(session):
    g = gym(session)
    first = t.complete_task(session, g["id"], MON)
    second = t.complete_task(session, g["id"], MON)
    assert first == {"task_id": g["id"], "title": "Gym", "done": True, "already_done": False}
    assert second["already_done"] is True
    assert count_completions(session, g["id"]) == 1  # one row, not two
    assert t.get_today(session, MON)["tasks"][0]["done"] is True


def test_completion_is_per_day(session):
    g = gym(session)
    t.complete_task(session, g["id"], MON)
    # Wednesday is a fresh day: Gym is not done yet.
    assert t.get_today(session, WED)["tasks"][0]["done"] is False


def test_complete_rejects_unscheduled_day(session):
    g = gym(session)
    with pytest.raises(TaskError, match=r"isn't scheduled today .*call get_today"):
        t.complete_task(session, g["id"], TUE)
    d = dentist(session)
    with pytest.raises(TaskError, match="isn't scheduled today"):
        t.complete_task(session, d["id"], MON)  # due Tuesday


def test_complete_rejects_unknown_and_archived(session):
    with pytest.raises(TaskError, match="task 999 not found; call list_tasks"):
        t.complete_task(session, 999, MON)
    g = gym(session)
    t.archive_task(session, g["id"])
    with pytest.raises(TaskError, match="is archived"):
        t.complete_task(session, g["id"], MON)


def test_uncomplete_and_noop(session):
    g = gym(session)
    t.complete_task(session, g["id"], MON)
    undone = t.uncomplete_task(session, g["id"], MON)
    assert undone["done"] is False and undone["already_done"] is False
    again = t.uncomplete_task(session, g["id"], MON)
    assert again["already_done"] is True  # nothing to undo: no error
    assert count_completions(session, g["id"]) == 0
    with pytest.raises(TaskError, match="not found"):
        t.uncomplete_task(session, 999, MON)


# --- add_task ----------------------------------------------------------------


def test_add_normalizes_and_sets_defaults(session):
    task = t.add_task(session, "  Read  ", "recurring", MON, repeat_days=" Fri, mon ,MON")
    assert task["title"] == "Read"
    assert task["repeat_days"] == "mon,fri"
    assert (task["source"], task["archived"], task["due_date"]) == ("duet", False, None)


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"kind": "recurring"}, "needs repeat_days"),
        ({"kind": "recurring", "repeat_days": "mon", "due_date": TUE}, "can't have a due_date"),
        ({"kind": "recurring", "repeat_days": "funday"}, "unknown day"),
        ({"kind": "one_off"}, "needs due_date"),
        ({"kind": "one_off", "due_date": TUE, "repeat_days": "mon"}, "can't have repeat_days"),
        ({"kind": "one_off", "due_date": date(2026, 12, 20)}, "in the past"),
        ({"kind": "weekly"}, "kind must be"),
        ({"kind": "recurring", "repeat_days": "mon", "title": "   "}, "title is empty"),
        ({"kind": "recurring", "repeat_days": "mon", "title": "x" * 201}, "under 200"),
    ],
)
def test_add_validation(session, kwargs, message):
    kwargs = {"title": "Task"} | kwargs
    with pytest.raises(TaskError, match=message):
        t.add_task(session, today=MON, **kwargs)


def test_add_one_off_today_is_allowed(session):
    assert dentist(session, due=MON)["due_date"] == "2026-12-21"


# --- update_task -------------------------------------------------------------


def test_update_fields(session):
    g = gym(session)
    updated = t.update_task(session, g["id"], MON, title="Gym (legs)", repeat_days="tue,thu")
    assert (updated["title"], updated["repeat_days"]) == ("Gym (legs)", "tue,thu")
    d = dentist(session)
    moved = t.update_task(session, d["id"], MON, due_date=WED)
    assert moved["due_date"] == "2026-12-23"


@pytest.mark.parametrize(
    "which, kwargs, message",
    [
        ("gym", {}, "nothing to change"),
        ("gym", {"due_date": WED}, "is recurring, so it has no due_date"),
        ("dentist", {"repeat_days": "mon"}, "is a one-off, so it has no repeat_days"),
        ("dentist", {"due_date": date(2026, 12, 1)}, "in the past"),
        ("gym", {"title": ""}, "title is empty"),
        ("gym", {"repeat_days": "nope"}, "unknown day"),
    ],
)
def test_update_validation(session, which, kwargs, message):
    task = gym(session) if which == "gym" else dentist(session)
    with pytest.raises(TaskError, match=message):
        t.update_task(session, task["id"], MON, **kwargs)


def test_update_rejects_archived_and_unknown(session):
    g = gym(session)
    t.archive_task(session, g["id"])
    with pytest.raises(TaskError, match="is archived"):
        t.update_task(session, g["id"], MON, title="New")
    with pytest.raises(TaskError, match="not found"):
        t.update_task(session, 999, MON, title="New")


# --- archive / list ----------------------------------------------------------


def test_archive_keeps_history_and_is_idempotent(session):
    g = gym(session)
    t.complete_task(session, g["id"], MON)
    assert t.archive_task(session, g["id"])["archived"] is True
    assert t.archive_task(session, g["id"])["archived"] is True  # again: no error
    assert count_completions(session, g["id"]) == 1  # history survives


def test_list_tasks(session):
    d = dentist(session)
    g = gym(session)
    listed = t.list_tasks(session)
    assert [x["id"] for x in listed] == [g["id"], d["id"]]  # recurring first
    assert listed[1]["due_date"] == "2026-12-22"
