"""The web app: one front door (MCP tools at /mcp) plus /health.

Duet and the iPhone widget both reach the tools through the Claude
connector, which holds the token. There are no REST endpoints: nothing
would call them (decision 2026-12-22, see CLAUDE.md). The tools live in
app/mcp_tools.py; the rules they apply live in app/core/.
"""

import os
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

from app.mcp_tools import mcp


@asynccontextmanager
async def lifespan(app: FastAPI):
    # A mounted sub-app's own startup code never runs, so we start the
    # MCP session manager here, in the parent app's lifespan.
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="todo-widget", lifespan=lifespan)


@app.get("/health")
def health():
    """Uptime check for Render and the keep-warm cron. Never needs a token,
    and never touches the database (so pings don't wake Neon)."""
    return {"status": "ok"}


# --- Token check --------------------------------------------------------------
# Every path except /health needs "Authorization: Bearer <API_TOKEN>".
#
# Fail closed: if API_TOKEN is missing, refuse every request (503) instead of
# letting everyone in. The server still starts, on purpose: if it crashed
# instead, Render would keep running the previous version, which may be the
# insecure one.
#
# A middleware, not a FastAPI dependency, because dependencies don't run for
# the mounted /mcp app.

OPEN_PATHS = {"/health"}
MIN_TOKEN_LENGTH = 32  # short tokens are guessable; use secrets.token_urlsafe(32)


def configured_token() -> str | None:
    token = os.environ.get("API_TOKEN", "").strip()
    return token if len(token) >= MIN_TOKEN_LENGTH else None


if configured_token() is None:
    print(
        f"WARNING: API_TOKEN is missing or shorter than {MIN_TOKEN_LENGTH} characters; "
        "refusing all requests except /health",
        flush=True,
    )


@app.middleware("http")
async def require_token(request, call_next):
    if request.url.path in OPEN_PATHS:
        return await call_next(request)
    token = configured_token()
    if token is None:
        return JSONResponse(
            {"error": "server has no valid API_TOKEN configured; set it in the host's environment"},
            status_code=503,
        )
    given = request.headers.get("authorization", "")
    # compare_digest takes the same time whether or not the strings match,
    # so an attacker can't guess the token one character at a time.
    if not secrets.compare_digest(given.encode(), f"Bearer {token}".encode()):
        return JSONResponse({"error": "missing or wrong token"}, status_code=401)
    return await call_next(request)


# --- Mount MCP last: Mount("/") matches every path, so our routes go first. --


def allowed_hosts_from_env(env=os.environ) -> list[str]:
    """Host headers the MCP endpoint accepts.

    Without our public hostname in this list, the SDK answers every MCP
    request with 421 Misdirected Request. Render sets RENDER_EXTERNAL_HOSTNAME
    (e.g. todo-widget.onrender.com) on its own, so we add it automatically.
    ALLOWED_HOSTS can add more, comma-separated; ":*" means any port.
    """
    hosts = ["localhost:*", "127.0.0.1:*"]
    for h in env.get("ALLOWED_HOSTS", "").split(","):
        # Be forgiving: accept "https://example.com/" as well as "example.com".
        h = h.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
        if h and h not in hosts:
            hosts.append(h)
    render_host = env.get("RENDER_EXTERNAL_HOSTNAME")
    if render_host and render_host not in hosts:
        hosts.append(render_host)
    return hosts


allowed_hosts = allowed_hosts_from_env()
print(f"MCP allowed hosts: {allowed_hosts}", flush=True)

app.mount(
    "/",
    mcp.streamable_http_app(
        # No per-client session kept in memory: Render's free tier restarts
        # and sleeps, which would wipe sessions anyway.
        stateless_http=True,
        # Reply to each request with one plain JSON body instead of a stream.
        json_response=True,
        transport_security=TransportSecuritySettings(allowed_hosts=allowed_hosts),
    ),
)
