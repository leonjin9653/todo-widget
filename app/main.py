"""Hello-world server: one FastAPI app with two front doors.

- REST routes (/health, /api/hello) for the iPhone widget and uptime checks.
- An MCP server mounted at /mcp for Claude (Duet) to use as a custom connector.

This is the step-1 experiment from CLAUDE.md, not the real app.
"""

import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import TypedDict

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

# --- MCP server -------------------------------------------------------------

mcp = MCPServer("todo-widget-hello")


class Greeting(TypedDict):
    # A typed return value makes the SDK send structured JSON plus a schema
    # describing it. A plain dict comes back as text only.
    message: str
    server_time: str


@mcp.tool()
def say_hello(name: str) -> Greeting:
    """Say hello to someone. A test tool that proves this connector works.

    Call this when the user asks to test the todo-widget connector.
    Pass the user's first name, or "friend" if you don't know it.
    """
    return {
        "message": f"Hello, {name}!",
        "server_time": datetime.now(timezone.utc).isoformat(),
    }


# --- FastAPI app ------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI):
    # A mounted sub-app's own startup code never runs, so we start the
    # MCP session manager here, in the parent app's lifespan.
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="todo-widget (hello world)", lifespan=lifespan)


@app.get("/health")
def health():
    """Uptime check for Render and the keep-warm cron. Never needs a token."""
    return {"status": "ok"}


@app.get("/api/hello")
def api_hello():
    """What the iPhone widget test fetches."""
    return {
        "message": "Hello from todo-widget!",
        "server_time": datetime.now(timezone.utc).isoformat(),
    }


# --- Test-only token check (question 3 of the hello-world test) -------------
# If HELLO_TOKEN is set, every path except /health needs
# "Authorization: Bearer <HELLO_TOKEN>". If it's unset, nothing is checked.
# This is a middleware, not a FastAPI dependency, because dependencies don't
# run for the mounted /mcp app.

OPEN_PATHS = {"/health"}


@app.middleware("http")
async def require_token(request, call_next):
    token = os.environ.get("HELLO_TOKEN")
    if token and request.url.path not in OPEN_PATHS and request.method != "OPTIONS":
        expected = f"Bearer {token}"
        given = request.headers.get("authorization", "")
        # compare_digest takes the same time whether or not the strings match,
        # so an attacker can't guess the token one character at a time.
        if not secrets.compare_digest(given.encode(), expected.encode()):
            return JSONResponse({"error": "missing or wrong token"}, status_code=401)
    return await call_next(request)


# CORS lets a web page on another origin read our responses. Added after the
# token middleware so it wraps it: even a 401 gets CORS headers.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["Authorization"],
)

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
