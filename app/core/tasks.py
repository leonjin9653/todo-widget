"""The checklist's business logic: plain functions, no MCP or HTTP here.

Each function takes a database Session and, when the day matters, `today`
(the logical day from logical_today()). Passing `today` in lets tests pick
any date. Functions flush but never commit: the caller decides when the
unit of work ends (session_scope() in the app, a rollback in tests).

Errors are TaskError with a message the AI can act on.
"""

from datetime import date
from typing import NotRequired, TypedDict

from sqlalchemy import delete, literal, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.dates import parse_repeat_days, weekday_code
from app.core.errors import TaskError
from app.core.history import Streak
from app.models import Completion, Task

USER_ID = 1  # single-user for now; every query still filters on it
MAX_TITLE_LENGTH = 200


# --- Result shapes (also the JSON the MCP tools return) ---------------------


class TodayTask(TypedDict):
    id: int
    title: str
    kind: str
    done: bool


class TodayList(TypedDict):
    date: str  # YYYY-MM-DD, the logical day
    weekday: str  # 'mon' ... 'sun'
    tasks: list[TodayTask]
    streak: NotRequired[Streak]  # added by the get_today tool


class CompletionResult(TypedDict):
    task_id: int
    title: str
    done: bool
    already_done: bool  # true if nothing changed (it was already in that state)


class TaskInfo(TypedDict):
    id: int
    title: str
    kind: str
    repeat_days: str | None
    due_date: str | None
    source: str
    external_id: str | None  # calendar event id for calendar-linked to-dos
    archived: bool
    already_existed: NotRequired[bool]  # add_task only: true if nothing was created
    note: NotRequired[str]  # add_task only: a hint for the AI


def _info(task: Task) -> TaskInfo:
    return {
        "id": task.id,
        "title": task.title,
        "kind": task.kind,
        "repeat_days": task.repeat_days,
        "due_date": task.due_date.isoformat() if task.due_date else None,
        "source": task.source,
        "external_id": task.external_id,
        "archived": task.archived,
    }


# --- Helpers -----------------------------------------------------------------


def _get_task(s: Session, task_id: int) -> Task:
    task = s.get(Task, task_id)
    if task is None or task.user_id != USER_ID:
        raise TaskError(f"task {task_id} not found; call list_tasks to see task ids")
    return task


def _require_active(task: Task) -> None:
    if task.archived:
        raise TaskError(
            f"task {task.id} '{task.title}' is archived; call list_tasks for active tasks"
        )


def _clean_title(title: str) -> str:
    title = title.strip()
    if not title:
        raise TaskError("title is empty; give the task a short name like 'Gym'")
    if len(title) > MAX_TITLE_LENGTH:
        raise TaskError(f"title is {len(title)} characters; keep it under {MAX_TITLE_LENGTH}")
    return title


def _clean_days(repeat_days: str) -> str:
    try:
        return ",".join(parse_repeat_days(repeat_days))
    except ValueError as e:
        raise TaskError(str(e)) from None


def _check_due_date(due_date: date, today: date) -> None:
    # Missed one-offs stay missed (CLAUDE.md), so no scheduling into the past.
    if due_date < today:
        raise TaskError(
            f"due_date {due_date.isoformat()} is in the past (today is {today.isoformat()}); "
            "pick today or a later date"
        )


def is_scheduled(task: Task, today: date) -> bool:
    """Is this task on the list for `today`?"""
    if task.kind == "recurring":
        return weekday_code(today) in (task.repeat_days or "").split(",")
    return task.due_date == today


# --- Reads -------------------------------------------------------------------


def get_today(s: Session, today: date) -> TodayList:
    """Today's list: recurring tasks for today's weekday plus one-offs due today.

    The SQL this builds:

        SELECT t.id, t.title, t.kind, (c.task_id IS NOT NULL) AS done
        FROM tasks t
        LEFT JOIN completions c ON c.task_id = t.id AND c.date = :today
        WHERE t.user_id = 1 AND NOT t.archived
          AND (   (t.kind = 'recurring'
                   AND ',' || t.repeat_days || ',' LIKE '%,' || :weekday || ',%')
               OR (t.kind = 'one_off' AND t.due_date = :today))
        ORDER BY t.kind DESC, t.id

    LEFT JOIN keeps tasks with no completion row (not done yet); a plain JOIN
    would drop them. The commas around repeat_days make 'mon' match only a
    whole day code; repeat_days is always stored normalized ('mon,wed,fri').
    """
    weekday = weekday_code(today)
    padded_days = literal(",") + Task.repeat_days + literal(",")
    query = (
        select(Task.id, Task.title, Task.kind, Completion.task_id.is_not(None).label("done"))
        .outerjoin(Completion, (Completion.task_id == Task.id) & (Completion.date == today))
        .where(Task.user_id == USER_ID, Task.archived.is_(False))
        .where(
            or_(
                (Task.kind == "recurring") & padded_days.like(f"%,{weekday},%"),
                (Task.kind == "one_off") & (Task.due_date == today),
            )
        )
        .order_by(Task.kind.desc(), Task.id)  # 'recurring' sorts after 'one_off', so DESC
    )
    tasks = [
        {"id": r.id, "title": r.title, "kind": r.kind, "done": r.done}
        for r in s.execute(query)
    ]
    return {"date": today.isoformat(), "weekday": weekday, "tasks": tasks}


def list_tasks(s: Session) -> list[TaskInfo]:
    """All active (not archived) tasks, recurring first."""
    query = (
        select(Task)
        .where(Task.user_id == USER_ID, Task.archived.is_(False))
        .order_by(Task.kind.desc(), Task.id)
    )
    return [_info(t) for t in s.scalars(query)]


# --- Checking off ------------------------------------------------------------


def complete_task(s: Session, task_id: int, today: date) -> CompletionResult:
    """Mark a task done for today. Doing it twice changes nothing (idempotent)."""
    task = _get_task(s, task_id)
    _require_active(task)
    if not is_scheduled(task, today):
        when = task.repeat_days if task.kind == "recurring" else f"due {task.due_date}"
        raise TaskError(
            f"task {task.id} '{task.title}' isn't scheduled today "
            f"({weekday_code(today)} {today.isoformat()}; it's {when}); "
            "call get_today for today's tasks"
        )
    # INSERT ... ON CONFLICT (task_id, date) DO NOTHING RETURNING task_id
    # The database ignores a second insert for the same day instead of
    # failing, so AI retries are safe. RETURNING tells us if a row was added.
    inserted = s.execute(
        insert(Completion)
        .values(task_id=task.id, date=today)
        .on_conflict_do_nothing(index_elements=["task_id", "date"])
        .returning(Completion.task_id)
    ).first()
    return {"task_id": task.id, "title": task.title, "done": True, "already_done": inserted is None}


def uncomplete_task(s: Session, task_id: int, today: date) -> CompletionResult:
    """Undo today's check. If it wasn't checked, nothing changes."""
    task = _get_task(s, task_id)
    # DELETE FROM completions WHERE task_id = :id AND date = :today
    result = s.execute(
        delete(Completion).where(Completion.task_id == task.id, Completion.date == today)
    )
    return {
        "task_id": task.id,
        "title": task.title,
        "done": False,
        "already_done": result.rowcount == 0,
    }


# --- Changing tasks ----------------------------------------------------------


def add_task(
    s: Session,
    title: str,
    kind: str,
    today: date,
    repeat_days: str | None = None,
    due_date: date | None = None,
    source: str = "duet",
    external_id: str | None = None,
) -> TaskInfo:
    """Create a recurring task (needs repeat_days) or a one-off (needs due_date).

    With external_id (a calendar event id) the task is calendar-linked:
    one-off only, and adding the same event twice returns the existing task
    instead of a duplicate, so retries and repeated requests are safe.
    """
    if external_id is not None:
        external_id = external_id.strip()
        if not external_id:
            raise TaskError("external_id is empty; pass the calendar event id, or leave it out")
        if kind != "one_off":
            raise TaskError("a calendar-linked task (external_id) must be kind 'one_off' with a due_date")
        existing = _find_by_external_id(s, external_id)
        if existing is not None:
            return _already_existed(existing, due_date)
        source = "calendar"

    title = _clean_title(title)
    if kind == "recurring":
        if not repeat_days:
            raise TaskError("a recurring task needs repeat_days, e.g. 'mon,wed,fri'")
        if due_date is not None:
            raise TaskError("a recurring task can't have a due_date; use kind 'one_off' for a single day")
        task = Task(title=title, kind=kind, repeat_days=_clean_days(repeat_days), source=source)
    elif kind == "one_off":
        if due_date is None:
            raise TaskError("a one-off task needs due_date (YYYY-MM-DD)")
        if repeat_days:
            raise TaskError("a one-off task can't have repeat_days; use kind 'recurring' to repeat")
        _check_due_date(due_date, today)
        task = Task(title=title, kind=kind, due_date=due_date, source=source)
    else:
        raise TaskError(f"kind must be 'recurring' or 'one_off', not '{kind}'")
    task.external_id = external_id
    try:
        # SAVEPOINT: if a parallel request inserted the same event a moment
        # ago, the UNIQUE (user_id, external_id) constraint stops this insert
        # and we return that task instead of failing.
        with s.begin_nested():
            s.add(task)
            s.flush()  # sends the INSERT so the database assigns task.id
    except IntegrityError:
        existing = _find_by_external_id(s, external_id) if external_id else None
        if existing is None:
            raise
        return _already_existed(existing, due_date)
    s.refresh(task)  # load server defaults (source, archived, ...)
    return _info(task)


def _find_by_external_id(s: Session, external_id: str) -> Task | None:
    """SELECT * FROM tasks WHERE user_id = 1 AND external_id = :external_id"""
    return s.scalars(
        select(Task).where(Task.user_id == USER_ID, Task.external_id == external_id)
    ).first()


def _already_existed(task: Task, due_date: date | None) -> TaskInfo:
    info = _info(task) | {"already_existed": True}
    if task.archived:
        info["note"] = (
            f"this calendar event was already added as task {task.id} and later archived; "
            "it was not added again"
        )
    elif due_date is not None and task.due_date != due_date:
        info["note"] = (
            f"already on the list for {task.due_date.isoformat()}; "
            f"call update_task with task_id {task.id} to move it"
        )
    else:
        info["note"] = f"already on the list as task {task.id}; nothing was added"
    return info


def update_task(
    s: Session,
    task_id: int,
    today: date,
    title: str | None = None,
    repeat_days: str | None = None,
    due_date: date | None = None,
) -> TaskInfo:
    """Rename a task, change a recurring task's days, or move a one-off's date."""
    task = _get_task(s, task_id)
    _require_active(task)
    if title is None and repeat_days is None and due_date is None:
        raise TaskError("nothing to change; pass title, repeat_days or due_date")
    if repeat_days is not None and task.kind != "recurring":
        raise TaskError(
            f"task {task.id} '{task.title}' is a one-off, so it has no repeat_days; "
            "change due_date instead, or archive it and add a recurring task"
        )
    if due_date is not None and task.kind != "one_off":
        raise TaskError(
            f"task {task.id} '{task.title}' is recurring, so it has no due_date; "
            "change repeat_days instead, or archive it and add a one-off task"
        )
    if title is not None:
        task.title = _clean_title(title)
    if repeat_days is not None:
        task.repeat_days = _clean_days(repeat_days)
    if due_date is not None:
        _check_due_date(due_date, today)
        task.due_date = due_date
    s.flush()
    return _info(task)


def archive_task(s: Session, task_id: int) -> TaskInfo:
    """Hide a task from all lists. Its completion history is kept."""
    task = _get_task(s, task_id)
    task.archived = True  # already archived: no change, no error
    s.flush()
    return _info(task)
