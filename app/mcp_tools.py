"""The MCP tools Duet and the widget use, through the Claude connector.

Each tool is a thin wrapper: open a database session, call the matching
function in app/core/tasks.py with today's logical date, and turn a rule
violation (TaskError) into a ToolError so the AI sees the message.

Docstrings and parameter descriptions are prompts: the AI reads them to
decide when and how to call each tool.
"""

from datetime import date
from typing import Annotated, Literal, TypedDict

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from app.core import tasks as core
from app.core.dates import logical_today
from app.core.errors import TaskError
from app.db import session_scope

mcp = MCPServer(
    "todo-widget",
    instructions=(
        "Leon's daily checklist. A 'day' ends at 3 AM Toronto time. "
        "Call get_today to see today's tasks and their ids before checking anything off."
    ),
)

READ_ONLY = ToolAnnotations(read_only_hint=True)
# Idempotent: calling twice with the same input has the same effect as once,
# so retries are safe.
IDEMPOTENT = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)

class TaskList(TypedDict):
    tasks: list[core.TaskInfo]


TaskId = Annotated[int, Field(description="The task's id, from get_today or list_tasks.")]


def run(fn, *args, **kwargs):
    """Call a core function in a database session; rule violations become ToolErrors."""
    try:
        with session_scope() as s:
            return fn(s, *args, **kwargs)
    except TaskError as e:
        raise ToolError(str(e)) from None


@mcp.tool(annotations=READ_ONLY)
def get_today() -> core.TodayList:
    """Today's checklist: each task's id, title and whether it's done.

    Call this first whenever the user asks what's on today, wants to check
    something off, or mentions a task by name: it gives you the task_id.
    "Today" ends at 3 AM, so just after midnight it is still the previous day.
    """
    return run(core.get_today, logical_today())


@mcp.tool(annotations=IDEMPOTENT)
def complete_task(task_id: TaskId) -> core.CompletionResult:
    """Mark a task done for today. Safe to repeat: a second call changes nothing.

    Call get_today first to find the task_id. Only tasks on today's list can
    be completed.
    """
    return run(core.complete_task, task_id, logical_today())


@mcp.tool(annotations=IDEMPOTENT)
def uncomplete_task(task_id: TaskId) -> core.CompletionResult:
    """Undo today's check on a task (mark it not done). Safe to repeat.

    Use when the user checked something off by mistake.
    """
    return run(core.uncomplete_task, task_id, logical_today())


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
) -> core.TaskInfo:
    """Add a new task to the checklist.

    For a habit, use kind 'recurring' with repeat_days. For a single
    to-do, use kind 'one_off' with due_date. Each call creates a new task,
    so call list_tasks first if it might already exist.
    """
    return run(core.add_task, title, kind, logical_today(), repeat_days=repeat_days, due_date=due_date)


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
    and one-off: archive it and add a new one instead.
    """
    return run(
        core.update_task, task_id, logical_today(),
        title=title, repeat_days=repeat_days, due_date=due_date,
    )


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True))
def archive_task(task_id: TaskId) -> core.TaskInfo:
    """Remove a task from the checklist. Its history is kept, but it won't appear again.

    Use when the user wants to delete or stop a task. Confirm with the user
    first if it's unclear which task they mean.
    """
    return run(core.archive_task, task_id)


@mcp.tool(annotations=READ_ONLY)
def list_tasks() -> TaskList:
    """Every active task, including ones not scheduled today, with ids and schedules.

    Use to find a task that isn't on today's list, or before adding a task
    to check it doesn't already exist.
    """
    return {"tasks": run(core.list_tasks)}
