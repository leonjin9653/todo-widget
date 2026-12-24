"""Calendar-linked to-dos: add_task with external_id (a Google Calendar event id)."""

from datetime import date

import pytest

from app.core import tasks as t
from app.core.errors import TaskError

MON, TUE, WED = date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23)


def link(session, due=TUE, event="evt_123", title="Lab report"):
    return t.add_task(session, title, "one_off", MON, due_date=due, external_id=event)


def test_links_the_event(session):
    task = link(session)
    assert (task["source"], task["external_id"]) == ("calendar", "evt_123")
    assert "already_existed" not in task


def test_same_event_twice_returns_the_existing_task(session):
    first = link(session)
    again = link(session)
    assert again["id"] == first["id"]
    assert again["already_existed"] is True
    assert "nothing was added" in again["note"]
    assert len(t.list_tasks(session)) == 1


def test_date_mismatch_gives_a_hint(session):
    first = link(session, due=TUE)
    again = link(session, due=WED)
    assert again["due_date"] == "2026-12-22"  # unchanged
    assert f"call update_task with task_id {first['id']}" in again["note"]


def test_archived_match_is_not_revived(session):
    first = link(session)
    t.archive_task(session, first["id"])
    again = link(session)
    assert again["archived"] is True and again["already_existed"] is True
    assert "not added again" in again["note"]
    assert t.list_tasks(session) == []


def test_recurring_with_external_id_is_rejected(session):
    with pytest.raises(TaskError, match="must be kind 'one_off'"):
        t.add_task(session, "Class", "recurring", MON, repeat_days="mon", external_id="evt_9")


def test_blank_external_id_is_rejected(session):
    with pytest.raises(TaskError, match="external_id is empty"):
        link(session, event="  ")


def test_todo_date_can_differ_from_the_event(session):
    # "Buy a gift the day before the party": any valid date is fine.
    assert link(session, due=MON, title="Buy gift")["due_date"] == "2026-12-21"


def test_different_events_make_different_tasks(session):
    link(session, event="evt_1")
    link(session, event="evt_2")
    assert len(t.list_tasks(session)) == 2


def test_list_tasks_shows_external_id(session):
    link(session)
    assert t.list_tasks(session)[0]["external_id"] == "evt_123"
