# todo-widget

A daily checklist that Claude can manage. Recurring habits and one-off tasks live in a small Postgres-backed server. An iPhone widget checks them off with a tap, and Claude reads and edits the list in conversation through a custom MCP connector.

<!-- Screenshot: add docs/widget.png, then uncomment.
<p align="center"><img src="docs/widget.png" alt="The todo-widget iPhone widget showing today's tasks and a streak" width="320"></p>
-->

> "Put the Christmas party on my calendar for today."
>
> *Done. Should it also go on your to-do list for today?*

## What it does

- **One list per day.** Recurring tasks (e.g. "Gym" on Mon/Wed/Fri) plus one-off tasks with a date.
- **Tap to check off** from a Home Screen or Lock Screen widget, made in the Claude iPhone app.
- **Manage it by talking to Claude:** "add stretching every weekday", "move the dentist to Friday", "how did my week go?"
- **Day streak:** how many days in a row you finished *everything* on the list.
- **Weekly summary:** complete days, and how often each task got done.
- **Calendar-linked to-dos:** when Claude adds events to your Google Calendar, it asks which ones should also go on the list, and links them so they aren't added twice.

## How it works

```mermaid
flowchart LR
    W[iPhone widget] --> C
    D[Claude chat] --> C
    C["Claude custom connector<br/>(holds the API token)"] -->|MCP over HTTPS| S
    S["FastAPI + MCP server<br/>(Docker on Render)"] --> DB[(Postgres on Neon)]
    GH[GitHub Actions cron] -.->|GET /health every 10 min| S
```

The server exposes **MCP tools**, the protocol Claude uses to call external services. The widget and the chat both reach the tools through the same Claude connector, so the token is stored in one place and never appears in widget code. All business rules live on the server in plain Python (`app/core/`), and the MCP tools (`app/mcp_tools.py`) are thin wrappers over them. The AI never decides what "today" or "done" means.

## Design decisions

- **"Done" belongs to a day, not to a task.** `tasks` holds what the tasks are and `completions` holds one row per task per day it was done. Recurring tasks need no daily reset, and history comes for free.
- **The day ends at 3 AM, not midnight.** Finishing the gym at 1 AM still counts for the day before. One function, `logical_today()`, decides the date, and it's tested across daylight-saving changes.
- **Streaks count complete days, not individual tasks.** A per-task streak breaks every time a schedule changes. Instead, a day counts if every task on *that day's* list was done. Schedules change, so the server stores each day's list as it happened (`days`, `day_tasks`). It records lazily: every tool call first fills in any finished days that have no record yet, then does its work. That's exact rather than estimated, because nothing can change a task without going through a tool.
- **MCP only, no REST API.** The widget turned out to work through the connector, and Claude won't embed a secret in widget code, so a REST API would have no caller. Adding one later means thin routes over the same `app/core` functions.
- **Auth fails closed.** Every request except `/health` needs `Authorization: Bearer <API_TOKEN>`. If the token isn't configured, or is under 32 characters, the server answers `503` instead of running unprotected. This came from a real incident: renaming an environment variable once left the endpoint open, because the old check skipped itself when its variable was missing.
- **Writes are idempotent.** AI clients retry, so completing a task twice is a no-op, and adding the same calendar event twice returns the existing task.
- **Calendar links are selective, never a sync.** Most calendar events aren't to-dos. Claude asks, and a picked event becomes a one-off task carrying the event id (`external_id`).
- **Errors are written for the AI.** The widget can't see HTTP status codes through the connector, so tools return messages Claude can act on, e.g. "task 42 isn't scheduled today; call get_today for today's tasks".

## MCP tools

| Tool | Does |
|---|---|
| `get_today` | Today's list with done/not done, plus the streak (`current`, `best`, `today_complete`) |
| `complete_task` / `uncomplete_task` | Check or uncheck a task for today (idempotent) |
| `add_task` | Add a recurring or one-off task, optionally linked to a calendar event |
| `update_task` | Rename, change repeat days, or move a one-off |
| `archive_task` | Hide a task but keep its history |
| `list_tasks` | Every active task, not just today's |
| `get_week_summary` | This or last week, Monday to Sunday: complete days and per-task counts |

## Stack

Python 3.13 · FastAPI · [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) v2 · SQLAlchemy 2 + Alembic · Postgres (Neon) · Docker · Render · GitHub Actions · uv

More than 100 pytest tests run against a real Postgres, both locally and in CI. They cover the 3 AM cutoff and daylight saving, idempotent writes, streak rules, history recording, migrations (up, down and drift checks), auth, and every tool end to end.

---

## Deploy your own

Each copy is self-hosted for one person: your own server, your own database, no accounts. Everything below runs on free tiers and takes about 15 minutes.

**You need:** a GitHub account, a [Render](https://render.com) account, a [Neon](https://neon.tech) account, and a Claude account that can add custom connectors (Settings → Connectors). The widget needs the Claude iPhone app.

### 1. Fork this repo

Use **Fork** at the top of this page. The rest of the steps use your fork.

### 2. Create the database (Neon)

1. Create a Neon project. Choose a region near you (AWS US East is fine for North America) and note it.
2. Open **Connect**. Copy the connection string twice:
   - **pooled**, with "Connection pooling" on (the host contains `-pooler`): the app uses this one;
   - **direct**, with pooling off: migrations use this one.

The tables are created automatically on the server's first start.

### 3. Deploy the server (Render)

Open this link, with `<you>` replaced by your GitHub username:

```
https://render.com/deploy?repo=https://github.com/<you>/todo-widget
```

Render reads [`render.yaml`](render.yaml), a *Blueprint* that describes the service as code.

1. When asked, paste the pooled string into `DATABASE_URL` and the direct string into `DATABASE_URL_UNPOOLED`.
2. `API_TOKEN` is generated for you.
3. If you don't live in Eastern time, change `TIMEZONE` afterwards (Render → your service → Environment), using an [IANA name](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones) such as `America/Vancouver`. An unknown name stops the server from starting, and the logs say why.
4. The Blueprint uses Render's Ohio region. If your Neon project is somewhere else, edit `region` in `render.yaml` before deploying. It can't be changed later.

Wait until the service shows **Live**. The logs should show `Running upgrade ... -> 0001` and `-> 0002`.

### 4. Check it

Copy `API_TOKEN` from Render → Environment. Paste it only into your terminal and the Claude connector, never into a chat. With [uv](https://docs.astral.sh/uv/) installed:

```sh
uv run python scripts/smoke.py https://<your-service>.onrender.com --token <API_TOKEN>
```

It checks `/health`, lists the tools and reads today's (empty) list.

### 5. Connect Claude

In Claude → Settings → Connectors → **Add custom connector**:

- **URL:** `https://<your-service>.onrender.com/mcp`
- **Authentication:** API key, sent as `Bearer`, with your `API_TOKEN` as the key

Start a new chat and try "add Stretch every day to my list", then "what's on today?".

### 6. Keep it awake

Render's free tier sleeps after 15 idle minutes, and waking takes up to a minute, which is too slow for a widget. A GitHub Actions job pings `/health` every 10 minutes:

1. In your fork, go to **Actions** and enable workflows (forks start with them turned off).
2. Go to **Settings → Secrets and variables → Actions → Variables** and add `HEALTH_URL` = `https://<your-service>.onrender.com/health`.

`/health` never touches the database, so Neon still sleeps and saves its free hours.

### 7. Make the widget

In the Claude iPhone app, ask for one. For example:

> Make me a Home Screen widget for my todo-widget connector. Show today's tasks from get_today as a checklist I can tap to check off (complete_task / uncomplete_task). Show the streak from get_today's streak.current as "🔥 N" when it's above 0, and a progress ring for done/total. Keep it clean and readable, with a refresh button.

Then adjust the design in the same chat until you like it.

### 8. Optional: calendar-linked to-dos

If Claude also has your Google Calendar connected, add this line to Claude → Settings → personal preferences:

> When I add events to my Google Calendar, ask whether any should go on my todo-widget list.

The server's instructions already ask Claude to do this. The preference makes it reliable when Claude is focused on the Calendar connector. Events you move or delete in the Calendar app itself aren't seen; ask Claude to make the change, and it updates the to-do as well.

### Costs and limits

- **$0.** Render's free tier gives 750 instance hours a month, which is enough for one always-on service. Neon's free plan is plenty for a checklist. GitHub Actions is free for public repos.
- GitHub turns off scheduled workflows in a repo with no activity for 60 days. If the widget gets slow, re-enable **Keep warm** on the Actions tab.
- Streaks start counting on the day you deploy; there's no backfill.

### Security

- The token is the only thing protecting your list. Keep it out of chats, code and screenshots.
- To rotate it, change `API_TOKEN` in Render (at least 32 characters; `uv run python -c "import secrets; print(secrets.token_urlsafe(32))"`), then update the connector in Claude.
- If the token is missing or too short, the server refuses everything except `/health`.

---

## Local development

Requires [uv](https://docs.astral.sh/uv/) and Docker.

```sh
uv sync                      # install dependencies
cp .env.example .env         # then set API_TOKEN to any 32+ character string
docker compose up -d         # local Postgres on port 5433 (dev db "todo", test db "todo_test")
uv run --env-file .env alembic upgrade head            # create the tables
uv run pytest                                          # run the tests (uses todo_test)
uv run --env-file .env uvicorn app.main:app --reload   # server at http://localhost:8000
```

`--env-file .env` loads your settings; the app doesn't read `.env` on its own.

Schema changes go through migrations: edit `app/models.py`, run `uv run --env-file .env alembic revision --autogenerate -m "..."`, read the generated file, then `uv run --env-file .env alembic upgrade head`. Adding `--sql` to `upgrade head` prints the SQL without running it.

## License

[MIT](LICENSE)
