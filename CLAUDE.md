# CLAUDE.md

## What this project is

A personal daily checklist that an AI assistant can manage. Leon keeps a recurring list of daily habits plus one-off tasks, checks them off on an iPhone widget, and Claude Duet reads and edits the list through a custom MCP connector served by this repo.

This is also a learning project. Leon is building it to get hands-on with Claude Code, Docker, and deployment before co-op. **When you introduce a new tool, pattern, or concept, explain it briefly.** Leon is also learning SQL, so show the SQL behind a query when it helps. Prefer clear, conventional code over clever code.

## Current status

**Step 7 part 2 (README, Deploy your own) in progress, 2026-12-24:** `README.md` (portfolio top half, deploy guide bottom half), MIT `LICENSE`, and a Render Blueprint `render.yaml` (service name `my-todo-widget`, so it never adopts Leon's hand-made `todo-widget` service; `render.yaml` has no effect on that service). `TIMEZONE` env var added (fails fast on unknown names). Keep-warm reads the `HEALTH_URL` repo variable (set to Leon's URL) and skips when it's unset. 109 tests. Remaining: Leon adds `docs/widget.png` (then uncomment the image in the README), and runs the README's deploy steps end to end on a throwaway Render service plus Neon project, then deletes both.

**Step 7 part 1 (day streak, weekly summary, calendar-linked to-dos) done, 2026-12-24:** live on Render; migration `0002` (`days`, `day_tasks`) applied on Neon; 106 tests. **Streak tracking started 2026-12-23** (no backfill; earlier days show `tracked: false`). Verified with Duet: streak and week summary are correct, and adding a calendar event made Duet ask on its own whether to put it on the list, then link it. On a repeated request Duet spotted the existing event itself, so the server's `external_id` dedupe is a backstop that hasn't been exercised live yet. 

**Step 6 (widget) done, 2026-12-23:** Leon polished the tap-to-check widget's design in the Claude app (no server changes).

**Step 5 (auth) done, 2026-12-23:** every request except `/health` needs `Authorization: Bearer <API_TOKEN>` (Claude connector sign-in: API key, Send as Bearer). **Fails closed:** a missing or short (<32 chars) `API_TOKEN` means `503` for everything but `/health`, and the server still starts so Render never falls back to an older, weaker build. Why: renaming `HELLO_TOKEN` on Render briefly left `/mcp` open, because the hello-world check skipped itself when its variable was missing. Rule: security checks deny by default when their config is missing. Verified with Duet after deploy. 78 tests.

**Step 4 (MVP tools) done, 2026-12-23:** the seven tools are live on Render and tested (73 tests, locally and in CI). Logic in `app/core/tasks.py`, MCP wrappers in `app/mcp_tools.py`. `say_hello` and `/api/hello` removed. **Write test passed:** a Claude-made iPhone widget lists today's tasks and checks/unchecks them through the connector (`get_today`, `complete_task`, `uncomplete_task`), which confirms the MCP-only decision. After deploying new tools, reconnect the connector in Claude so it picks up the new tool list.

**Step 3 (database) done, 2026-12-22:** `tasks` and `completions` tables (migration `0001`) are live on Neon (Postgres 18), applied by the container on deploy. `logical_today()` and weekday helpers live in `app/core/dates.py`. 38 tests pass locally and in GitHub Actions (`tests.yml`). Render has `DATABASE_URL` (Neon pooled) and `DATABASE_URL_UNPOOLED` (Neon direct). No MCP tools use the database yet; that's step 4.

**Step 2 (keep-warm cron) done, 2026-12-22:** `.github/workflows/keep-warm.yml` pings `/health` (URL from the `HEALTH_URL` repo variable) every 10 min on the `ubuntu-slim` runner. The repo is **public**, so GitHub Actions is free with no limit, and the whole project costs $0. GitHub disables scheduled workflows in a public repo after 60 days with no commits: if the server starts sleeping, re-enable the workflow on the Actions tab. Public also means: never commit secrets; they live in `.env` (git-ignored) and in Render's settings.

**Step 1 (hello-world test) done, 2026-12-21.** Live at `https://todo-widget.onrender.com` (MCP endpoint `/mcp`), auto-deploys from `main`. Update this section as milestones finish.

Answers from the hello-world test:
1. **Duet as a custom connector: yes.** URL `https://todo-widget.onrender.com/mcp`, Streamable HTTP.
2. **Auth: a pasted token works; no OAuth needed.** Connector sign-in "API key", sent as `Authorization: Bearer <token>`. With the server rejecting tokenless requests (401), Duet still works.
3. **iPhone widget: yes, through the connector, not by calling the URL.** Claude won't put a bearer token in widget code. It builds the widget on the connector's MCP tools instead, so the connector supplies the token. Data is live: `server_time` changes on each refresh, and there's a refresh button that calls right away.

What this means for later steps:
- The widget uses the **MCP tools**, not REST endpoints. Decided 2026-12-22: MCP-only (see Architecture).
- The widget can't see HTTP status codes through the connector, so tools must report errors in the JSON they return (already a tool design rule).
- The widget also works on the **Lock Screen**.
- The token was replaced with a fresh value after testing (the old one had been pasted into a chat). It was named `HELLO_TOKEN` until step 5; now `API_TOKEN`.

Notes for the code:
- MCP Python SDK is **v2**: `from mcp.server import MCPServer` (`FastMCP` was renamed, and v1 tutorials won't work).
- The MCP endpoint checks the `Host` header; Render's hostname is added automatically from `RENDER_EXTERNAL_HOSTNAME`, otherwise requests get `421`.
- Tools should return a `TypedDict`/model, not a bare `dict`, to send structured JSON.

## Stack

- **Python** with **FastAPI** (hosts `/health` and the MCP mount) and the official **MCP Python SDK**
- **Postgres**: managed on **Neon** in production, local Postgres for development
- **SQLAlchemy** for database access (keeps a later DB switch to a config change)
- **Docker**: the app ships as a container built from a `Dockerfile`
- **Render** hosts the container and auto-deploys from GitHub on push
- **GitHub Actions cron** pings `/health` every ~10 minutes so Render's free tier never sleeps

Leon develops on **Windows** (Docker Desktop available). There is no Mac, so no native Swift/iOS code. The iPhone widget is a Claude-made widget that talks to this server through the Claude connector.

## Architecture

```
iPhone widget ─┐
               ├─> Claude connector ──> Render (FastAPI + MCP server, this repo) ──> Neon (Postgres)
Claude Duet ───┘   (holds the token)
```

**One front door: MCP tools** at `/mcp`. Duet and the widget both reach them through the Claude custom connector, which stores the token. `/health` is the only plain HTTP route. The tools (`app/mcp_tools.py`) are thin wrappers over plain functions in `app/core/`, so rules like the 3 AM cutoff live in exactly one place.

**No REST endpoints (decided 2026-12-22).** The hello-world test showed the widget uses the connector, and Claude won't put a token in widget code, so nothing would call REST. If a non-Claude client is ever needed (iOS Shortcuts, a web page), add thin FastAPI routes over the same `app/core` functions.

Duet runs in Anthropic's cloud, so the server must be reachable at a public HTTPS URL. Nothing is "local only."

**Hosting model: self-hosted.** Each person who uses this deploys their own copy with their own database. Design for one user, with no accounts or sign-up. Every table still carries `user_id`, directly or through a foreign key (`completions` gets it via `task_id`), so a shared multi-user version stays possible later. Don't build multi-user features now.

## Data model

Key idea: **"done" is not a property of a task.** A task is done *on a given day*, so definitions and history live in separate tables.

**`tasks`**: what the tasks are

| column | notes |
|---|---|
| `id` | primary key |
| `user_id` | always `1` for now |
| `title` | e.g. "Gym" |
| `kind` | `recurring` or `one_off` |
| `repeat_days` | recurring only, e.g. `mon,tue,wed,thu,fri` |
| `due_date` | one-off only |
| `source` | `manual`, `duet`, or `calendar` |
| `external_id` | e.g. Google Calendar event id, to prevent duplicate imports later |
| `archived` | boolean. "Deleting" a task archives it so history and streaks survive |

**`completions`**: what happened

| column | notes |
|---|---|
| `task_id` | FK to `tasks.id` |
| `date` | the "logical day" (see below) |
| `completed_at` | timestamp |

One row means "task X was done on day D." Unique on `(task_id, date)`. Unchecking deletes the row.

**`days`** and **`day_tasks`**: each logical day's list, recorded as it happened (migration `0002`)

| table | columns | notes |
|---|---|---|
| `days` | `user_id`, `date`, `scheduled`, `done` | One row per tracked day: how many tasks were on the list, how many were done. A summary of `day_tasks`, kept on purpose so the streak is a simple query |
| `day_tasks` | `date`, `task_id`, `done` | Which tasks were on that day's list |

Why: "was last Tuesday complete?" needs last Tuesday's list, and schedules change, so it can't be rebuilt later. **Only `app/core/history.py` writes these.** Every tool call (`run()` in `app/mcp_tools.py`) does `fill_gaps` → the tool's work → `record_today`. Filling gaps from the *current* schedules is exact because every change goes through a tool, and each tool fills gaps before changing anything. Never edit tasks outside the tools (e.g. by hand in SQL) without thinking about this.

## Business rules (the server owns these, never the AI)

- **Time zone:** the `TIMEZONE` env var, default `America/Toronto` (Leon's). All date logic uses `TIMEZONE` from `app/core/dates.py`.
- **The day ends at 3 AM.** "Today" = current Toronto time minus 3 hours, then take the date. So 1 AM on Dec 21 still counts as Dec 20. Put this in one function (e.g. `logical_today()`) and use it everywhere.
- **Today's list** = active recurring tasks whose `repeat_days` include today's weekday + active one-off tasks with `due_date` = today, joined with today's completions.
- **Missed one-off tasks stay missed.** No automatic rollover. Duet can move a task with `update_task` if asked.
- **Idempotent writes.** Completing an already-completed task is a no-op, not a second row. AI clients retry.
- **Day streak** (decided with Leon, 2026-12-23): days in a row where **every task on that day's list** was done. Every task counts: recurring, one-off, calendar-linked. Not per task: Leon's schedule is fluid, and per-task streaks would break on every schedule change.
  - A day with nothing on the list is **skipped** (neither adds nor breaks).
  - The list is **final at 3 AM**: moving or archiving an unfinished task during the day can still leave the day complete.
  - An unfinished **today doesn't break** the streak; a finished today adds 1.
  - A day with no tool calls at all is recorded with its scheduled tasks, none done (it breaks the streak if anything was scheduled).
- **Week** = Monday to Sunday.
- **Calendar-linked to-dos** (decided 2026-12-23): selective, never a sync. When Leon adds events to Google Calendar through Duet, **Duet asks** which should also go on the list. Picked events become one-offs with `external_id` = the event id and `due_date` = the event's date unless he asks for another (e.g. the day before). Adding the same event again returns the existing task. Moving or cancelling an event only updates the to-do when Leon does it through Duet; edits in the Calendar app aren't seen. This behaviour lives in prompts (server instructions, `add_task` docstring), so Leon also has this line in Claude → Settings → personal preferences: "When I add events to my Google Calendar, ask whether any should go on my todo-widget list."

## MCP tools (MVP)

| tool | inputs | does |
|---|---|---|
| `get_today` | none | Today's list: date, weekday, and each task's id, title, kind, done |
| `complete_task` | `task_id` | Mark done for **today only** (idempotent). Rejects tasks not scheduled today, so history only holds scheduled days |
| `uncomplete_task` | `task_id` | Undo today's check (today only; no-op if not done) |
| `add_task` | `title`, `kind`, `repeat_days` or `due_date` | Create a task (`source="duet"` when Duet calls it) |
| `update_task` | `task_id`, fields to change | Rename, change days, or move a one-off task's date |
| `archive_task` | `task_id` | Hide the task, keep its history |
| `list_tasks` | none | All active tasks, not just today's (includes `external_id`) |
| `get_week_summary` | `week`: `this` or `last` | Per-day scheduled/done/complete, per-task on-list/done counts, totals. `tracked: false` = before tracking started |

`get_today` also returns `streak: {current, best, today_complete}`. `add_task` takes an optional `external_id` (calendar event id): one-off only, `source='calendar'`, returns `already_existed: true` plus a `note` instead of a duplicate.

No date parameter on complete/uncomplete for the MVP (decided 2026-12-22); the 3 AM rule covers late nights. Revisit if fixing past days is missed. Changing a task's `kind` isn't supported: archive it and add a new one.

**Deploying copies:** `README.md` → Deploy your own; `render.yaml` is the Blueprint.

**Tool design rules**
- Few tools, shaped around intent. Never expose raw SQL or generic CRUD.
- Tool descriptions are prompts. Say when and how to use each one, e.g. *"Marks a task done for today. Call get_today first to find the task_id."*
- Return clear, small JSON. Return helpful error messages the AI can act on ("task 42 not found; call list_tasks").
- Calendar-linked to-dos need no extra tool: Duet reads and edits Google Calendar through its own connector and calls `add_task` with `external_id`.

## Authentication

Every request except `/health` must be authenticated. The plan is a long random **secret token** checked on each request, read from an env var, with a `401` for anything else.

**Answered (hello-world test):** a pasted token works. Claude's connector "API key" option sends it as `Authorization: Bearer <token>`, so OAuth isn't needed.

## Configuration

All secrets come from environment variables, never from code or git:
- `DATABASE_URL`: Postgres connection string (Neon in prod)
- `API_TOKEN`: the secret token, at least 32 characters. **Fails closed:** if it's missing or too short, every request except `/health` gets `503`.
- `TIMEZONE`: IANA name, default `America/Toronto`. **Fails fast:** an unknown name stops startup.
- GitHub repo variable `HEALTH_URL` (not a secret): the URL keep-warm pings.

Keep a committed `.env.example` with placeholder values. `.env` is in `.gitignore`.

## Build order

1. **Hello-world test.** A minimal FastAPI + MCP server with one dummy tool and `/health`, Dockerized and deployed to Render. Then check:
   1. Can Duet use it as a custom connector?
   2. Can a Claude-made iPhone widget call it?
   3. What auth does the connector need (token vs OAuth)?
2. Keep-warm GitHub Actions cron.
3. Database: schema, migrations, `logical_today()`, with tests.
4. The seven MVP tools, with tests.
5. Auth (based on step 1's answer).
6. The iPhone widget: tap-to-check list.
7. Day streak, weekly summary, calendar-linked to-dos; then a README with a "Deploy" path for other users.

## Working with the database

- Local Postgres runs in Docker: `docker compose up -d` (port **5433**, because a native Postgres on this PC uses 5432). Dev DB `todo`, test DB `todo_test`. SQL shell: `docker compose exec db psql -U todo todo`.
- Change the schema only through migrations: edit `app/models.py`, then `uv run alembic revision --autogenerate -m "..."`, **read the generated file**, then `uv run alembic upgrade head`. Never hand-edit the production database.
- `uv run alembic upgrade head --sql` prints the SQL a migration will run.
- The container runs `alembic upgrade head` on start (`scripts/start.sh`); Render's free tier has no pre-deploy step.
- `/health` must never touch the database: Neon sleeps after 5 idle minutes, and keep-warm pings would otherwise use up its free hours.
- Production: `DATABASE_URL` = Neon pooled URL (app), `DATABASE_URL_UNPOOLED` = Neon direct URL (migrations).

## Conventions

- Keep startup light (no heavy imports or work at boot) so cold starts stay short.
- Business logic lives in plain Python functions in `app/core/` that take a `Session` (and `today` when it matters). MCP tools, and any future HTTP routes, only wrap them. Test those functions directly.
- Write tests for date logic especially: the 3 AM cutoff, weekday matching, and idempotent completion.
- Use `pytest`. Run tests before saying something works.
- Commit small, with clear messages.
