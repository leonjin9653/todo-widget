"""The web app around the tools: /health, the token check, the Host check."""

import pytest
from fastapi.testclient import TestClient

from app.main import allowed_hosts_from_env, app

# The MCP endpoint only accepts allowed Host headers, so talk to "localhost:8000"
# instead of TestClient's default "testserver".
BASE_URL = "http://localhost:8000"
TOKEN = "t" * 40  # any value of at least 32 characters
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(scope="module")
def _shared_client():
    # "with" runs the app's lifespan, which starts the MCP session manager.
    # The SDK allows that only once per process, so all tests share one client.
    with TestClient(app, base_url=BASE_URL) as c:
        yield c


@pytest.fixture
def client(_shared_client, monkeypatch):
    # Each test starts with a valid token configured; tests can change it.
    monkeypatch.setenv("API_TOKEN", TOKEN)
    return _shared_client


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_no_rest_endpoints(client):
    # MCP-only (CLAUDE.md): the old hello-world route is gone.
    assert client.get("/api/hello", headers=AUTH).status_code == 404


def test_token_required(client):
    assert client.post("/mcp", json={}).status_code == 401
    assert client.post("/mcp", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/mcp", json={}, headers={"Authorization": TOKEN}).status_code == 401  # no "Bearer"
    # With the right token the request reaches the MCP server (which then
    # rejects this empty body for its own reasons, but not with 401).
    assert client.post("/mcp", json={}, headers=AUTH).status_code not in (401, 503)


@pytest.mark.parametrize("value", [None, "", "   ", "too-short"])
def test_fails_closed_without_a_valid_token(client, monkeypatch, value):
    # Missing or weak API_TOKEN: nobody gets in, not even with a guess.
    if value is None:
        monkeypatch.delenv("API_TOKEN")
    else:
        monkeypatch.setenv("API_TOKEN", value)
    assert client.post("/mcp", json={}).status_code == 503
    assert client.post("/mcp", json={}, headers={"Authorization": f"Bearer {value}"}).status_code == 503
    assert client.get("/health").status_code == 200  # uptime checks still work


def test_old_hello_token_is_ignored(client, monkeypatch):
    # The hello-world variable no longer does anything.
    monkeypatch.delenv("API_TOKEN")
    monkeypatch.setenv("HELLO_TOKEN", TOKEN)
    assert client.post("/mcp", json={}, headers=AUTH).status_code == 503


def test_health_needs_no_token(client):
    assert client.get("/health").status_code == 200


def test_mcp_endpoint_rejects_unknown_host(client):
    r = client.post("/mcp", json={}, headers={"Host": "evil.example.com", **AUTH})
    assert r.status_code == 421


def test_health_never_touches_database(client, monkeypatch):
    # Neon sleeps when idle; the keep-warm pings must not wake it.
    # With an unreachable database, /health must still answer instantly.
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody:x@10.255.255.1:1/none")
    assert client.get("/health").json() == {"status": "ok"}


def test_allowed_hosts_from_env():
    assert allowed_hosts_from_env({}) == ["localhost:*", "127.0.0.1:*"]
    # Render's automatic hostname is added.
    hosts = allowed_hosts_from_env({"RENDER_EXTERNAL_HOSTNAME": "todo-widget.onrender.com"})
    assert "todo-widget.onrender.com" in hosts
    # A pasted URL is cleaned up to a bare hostname.
    hosts = allowed_hosts_from_env({"ALLOWED_HOSTS": " https://example.com/ ,other.com"})
    assert hosts[2:] == ["example.com", "other.com"]
