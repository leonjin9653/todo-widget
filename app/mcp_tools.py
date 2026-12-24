"""The MCP tools Duet and the widget use, through the Claude connector.

Each tool is a thin wrapper around app/core: run() opens a database
session, works out today's logical date once, keeps the day history up to
date (see app/core/history.py), and turns a rule violation (TaskError)
into a ToolError so the AI sees the message.

Docstrings and parameter descriptions are prompts: the AI reads them to
decide when and how to call each tool.
"""

from collections.abc import Callable
from datetime import date
from typing import Annotated, Literal, TypedDict, TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
from sqlalchemy.orm import Session

from app.core import history
from app.core import tasks as core
from app.core.dates import TIMEZONE, logical_today
from app.core.errors import TaskError
from app.db import session_scope

CALENDAR_INSTRUCTIONS = (
    "Calendar-linked to-dos: when the user adds events to their Google Calendar in a "
    "conversation, ask which (if any) should also go on their to-do list. For each one they "
    "pick, call add_task with kind 'one_off', the event's id as external_id, and the event's "
    "date as due_date unless they ask for another date (e.g. 'the day before'). Never add "
    "calendar events to the list without asking."
)

mcp = MCPServer(
    "todo-widget",
    instructions=(
        f"The user's daily checklist. A 'day' ends at 3 AM ({TIMEZONE.key} time). "
        "Call get_today to see today's tasks and their ids before checking anything off. "
        "The streak counts days in a row where every task on the list was done. "
        + CALENDAR_INSTRUCTIONS
    ),
)

# Read-only hints: these tools never change the user's tasks or checks. They do
# write internal day-history bookkeeping, which isn't user-visible state.
READ_ONLY = ToolAnnotations(read_only_hint=True)
# Idempotent: calling twice with the same input has the same effect as once,
# so retries are safe.
IDEMPOTENT = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)

T = TypeVar("T")


class TaskList(TypedDict):
    tasks: list[core.TaskInfo]


TaskId = Annotated[int, Field(description="The task's id, from get_today or list_tasks.")]


def run(work: Callable[[Session, date], T]) -> T:
    """Run one tool call: work(session, today) inside a unit of work.

    Order matters for the day history: record finished days *before* the
    change (so they're judged by the lists they ended with), then rewrite
    today's row *after* it.
    """
    today = logical_today()
    try:
        with session_scope() as s:
            history.fill_gaps(s, today)
            result = work(s, today)
            history.record_today(s, today)
            return result
    except TaskError as e:
        raise ToolError(str(e)) from None


@mcp.tool(annotations=READ_ONLY)
def get_today() -> core.TodayList:
    """Today's checklist: each task's id, title and whether it's done, plus the day streak.

    Call this first whenever the user asks what's on today, wants to check
    something off, or mentions a task by name: it gives you the task_id.
    "Today" ends at 3 AM, so just after midnight it is still the previous day.
    streak.current = days in a row with every task done (today counts once
    it's all done; an unfinished today doesn't break it).
    """

    def work(s: Session, today: date) -> core.TodayList:
        result = core.get_today(s, today)
        result["streak"] = history.get_streak(s, today)
        return result

    return run(work)


@mcp.tool(annotations=IDEMPOTENT)
def complete_task(task_id: TaskId) -> core.CompletionResult:
    """Mark a task done for today. Safe to repeat: a second call changes nothing.

    Call get_today first to find the task_id. Only tasks on today's list can
    be completed.
    """
    return run(lambda s, today: core.complete_task(s, task_id, today))


@mcp.tool(annotations=IDEMPOTENT)
def uncomplete_task(task_id: TaskId) -> core.CompletionResult:
    """Undo today's check on a task (mark it not done). Safe to repeat.

    Use when the user checked something off by mistake.
    """
    return run(lambda s, today: core.uncomplete_task(s, task_id, today))


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False))
def add_task(
    title: Annotated[str, Field(description="Short name, e.g. 'Gym' or 'Call dentist'.")],
    kind: Annotated[
        Literal["recurring", "one_off"],
        Field(description="'recurring' repeats on weekdays; 'one_off' happens on one date."),
    ],
    repeat_days: Annotated[
        str | None,
        Field(description="Recurring only: comma-separated days, e.g. 'mon,wed,fri'. Every day: 'mon,tue,wed,thu,fri,sat,sun'."),
    ] = None,
    due_date: Annotated[
        date | None, Field(description="One-off only: the date, YYYY-MM-DD. Today or later.")
    ] = None,
    external_id: Annotated[
        str | None,
        Field(description="Only for a to-do linked to a Google Calendar event: the event's id. "
                          "Adding the same event again returns the existing task instead of a duplicate."),
    ] = None,
) -> core.TaskInfo:
    """Add a new task to the checklist.

    For a habit, use kind 'recurring' with repeat_days. For a single
    to-do, use kind 'one_off' with due_date. Without external_id each call
    creates a new task, so call list_tasks first if it might already exist.

    Calendar-linked to-dos: when the user adds events to their Google
    Calendar, ask which (if any) should also go on the to-do list. For each
    one they pick, pass kind 'one_off', the event id as external_id, and the
    event's date as due_date unless they ask for another date. If the result
    has already_existed: true, read its note.
    """
    return run(lambda s, today: core.add_task(
        s, title, kind, today, repeat_days=repeat_days, due_date=due_date, external_id=external_id,
    ))


@mcp.tool(annotations=IDEMPOTENT)
def update_task(
    task_id: TaskId,
    title: Annotated[str | None, Field(description="New name.")] = None,
    repeat_days: Annotated[
        str | None, Field(description="Recurring tasks only: new days, e.g. 'tue,thu'.")
    ] = None,
    due_date: Annotated[
        date | None, Field(description="One-off tasks only: new date, YYYY-MM-DD.")
    ] = None,
) -> core.TaskInfo:
    """Rename a task, change a recurring task's days, or move a one-off to another date.

    Pass only the fields to change. A task can't switch between recurring
    and one-off: archive it and add a new one instead. If the user moves a
    Google Calendar event, call list_tasks, find the task whose external_id
    is that event's id, and move it here too.
    """
    return run(lambda s, today: core.update_task(
        s, task_id, today, title=title, repeat_days=repeat_days, due_date=due_date,
    ))


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True))
def archive_task(task_id: TaskId) -> core.TaskInfo:
    """Remove a task from the checklist. Its history is kept, but it won't appear again.

    Use when the user wants to delete or stop a task. Confirm with the user
    first if it's unclear which task they mean. If the user cancels a Google
    Calendar event, call list_tasks, find the task whose external_id is that
    event's id, and archive it.
    """
    return run(lambda s, today: core.archive_task(s, task_id))


@mcp.tool(annotations=READ_ONLY)
def list_tasks() -> TaskList:
    """Every active task, including ones not scheduled today, with ids, schedules and external_id.

    Use to find a task that isn't on today's list, before adding a task to
    check it doesn't already exist, or to find the to-do linked to a calendar
    event (by external_id).
    """
    return run(lambda s, today: {"tasks": core.list_tasks(s)})


@mcp.tool(annotations=READ_ONLY)
def get_week_summary(
    week: Annotated[
        Literal["this", "last"],
        Field(description="'this' = Monday to today; 'last' = the previous Monday to Sunday."),
    ] = "this",
) -> history.WeekSummary:
    """How a week went: complete days, tasks done per day, and how often each task got done.

    Use when the user asks how their week is going or how last week went.
    A day is complete when every task on its list was done. Days with
    tracked: false are before streak tracking started; leave them out.
    Weeks run Monday to Sunday.
    """
    return run(lambda s, today: history.week_summary(s, today, week))
