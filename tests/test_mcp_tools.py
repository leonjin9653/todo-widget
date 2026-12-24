"""The MCP tools end to end: MCP client -> tool -> core logic -> Postgres.

Uses the SDK's in-process client, so no web server is needed. Writes are
committed for real, so `clean_db` empties the test database around each test.
"""

import pytest
from mcp import Client

from app.core.dates import logical_today
from app.mcp_tools import mcp

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("clean_db")]

TODAY = logical_today().isoformat()


async def call(c, name, **args):
    result = await c.call_tool(name, args)
    assert not result.is_error, result.content
    return result.structured_content


async def test_eight_tools_with_hints():
    async with Client(mcp) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert set(tools) == {
        "get_today", "complete_task", "uncomplete_task",
        "add_task", "update_task", "archive_task", "list_tasks", "get_week_summary",
    }
    assert tools["get_week_summary"].annotations.read_only_hint is True
    assert tools["get_today"].annotations.read_only_hint is True
    assert tools["list_tasks"].annotations.read_only_hint is True
    assert tools["complete_task"].annotations.idempotent_hint is True
    assert tools["archive_task"].annotations.destructive_hint is True
    assert tools["add_task"].annotations.idempotent_hint is False
    # kind is a fixed choice, so the AI sees the allowed values.
    assert tools["add_task"].input_schema["properties"]["kind"]["enum"] == ["recurring", "one_off"]


async def test_daily_flow():
    async with Client(mcp) as c:
        task = await call(c, "add_task", title="Dentist", kind="one_off", due_date=TODAY)
        assert task["source"] == "duet"

        today = await call(c, "get_today")
        assert today["date"] == TODAY
        assert today["tasks"] == [{"id": task["id"], "title": "Dentist", "kind": "one_off", "done": False}]
        assert today["streak"] == {"current": 0, "best": 0, "today_complete": False}

        done = await call(c, "complete_task", task_id=task["id"])
        assert done["done"] is True and done["already_done"] is False
        again = await call(c, "complete_task", task_id=task["id"])  # an AI retry
        assert again["already_done"] is True
        after = await call(c, "get_today")
        assert after["tasks"][0]["done"] is True
        # Everything on today's list is done: today counts toward the streak.
        assert after["streak"] == {"current": 1, "best": 1, "today_complete": True}
        week = await call(c, "get_week_summary")
        assert week["totals"]["complete_days"] == 1

        await call(c, "uncomplete_task", task_id=task["id"])
        assert (await call(c, "get_today"))["tasks"][0]["done"] is False

        await call(c, "update_task", task_id=task["id"], title="Dentist 3pm")
        listed = await call(c, "list_tasks")
        assert [x["title"] for x in listed["tasks"]] == ["Dentist 3pm"]

        await call(c, "archive_task", task_id=task["id"])
        assert (await call(c, "get_today"))["tasks"] == []


async def test_rule_violation_reaches_the_ai_as_a_readable_error():
    async with Client(mcp) as c:
        result = await c.call_tool("complete_task", {"task_id": 42})
    assert result.is_error
    assert "task 42 not found; call list_tasks" in result.content[0].text


async def test_bad_date_format_is_rejected():
    async with Client(mcp) as c:
        result = await c.call_tool("add_task", {"title": "X", "kind": "one_off", "due_date": "next friday"})
    assert result.is_error
