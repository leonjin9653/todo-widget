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
# If HELLO_TOKEN is set, every path except /health needs
# "Authorization: Bearer <HELLO_TOKEN>". If it's unset, nothing is checked.
# (Renamed and finalized in step 5.) A middleware, not a FastAPI dependency,
# because dependencies don't run for the mounted /mcp app.

OPEN_PATHS = {"/health"}


@app.middleware("http")
async def require_token(request, call_next):
    token = os.environ.get("HELLO_TOKEN")
    if token and request.url.path not in OPEN_PATHS:
        expected = f"Bearer {token}"
        given = request.headers.get("authorization", "")
        # compare_digest takes the same time whether or not the strings match,
        # so an attacker can't guess the token one character at a time.
        if not secrets.compare_digest(given.encode(), expected.encode()):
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
