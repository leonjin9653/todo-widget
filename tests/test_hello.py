import pytest
from fastapi.testclient import TestClient
from mcp import Client

from app.main import app, mcp

# The MCP endpoint only accepts allowed Host headers, so talk to "localhost:8000"
# instead of TestClient's default "testserver".
BASE_URL = "http://localhost:8000"


@pytest.fixture(scope="module")
def _shared_client():
    # "with" runs the app's lifespan, which starts the MCP session manager.
    # The SDK allows that only once per process, so all tests share one client.
    with TestClient(app, base_url=BASE_URL) as c:
        yield c


@pytest.fixture
def client(_shared_client, monkeypatch):
    # Each test starts with no token configured; tests that need one set it.
    monkeypatch.delenv("HELLO_TOKEN", raising=False)
    return _shared_client


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_api_hello_without_token_configured(client):
    r = client.get("/api/hello")
    assert r.status_code == 200
    assert r.json()["message"] == "Hello from todo-widget!"


def test_token_required_when_configured(client, monkeypatch):
    monkeypatch.setenv("HELLO_TOKEN", "s3cret")
    assert client.get("/api/hello").status_code == 401
    assert client.get("/api/hello", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/hello", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    # The MCP endpoint is protected too.
    assert client.post("/mcp", json={}).status_code == 401


def test_health_open_even_with_token(client, monkeypatch):
    monkeypatch.setenv("HELLO_TOKEN", "s3cret")
    assert client.get("/health").status_code == 200


def test_mcp_endpoint_rejects_unknown_host(client):
    r = client.post("/mcp", json={}, headers={"Host": "evil.example.com"})
    assert r.status_code == 421


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio  # anyio (installed with mcp) lets pytest run async tests
async def test_say_hello_tool():
    # Connect to the MCP server in-process, the way the SDK's testing guide shows.
    async with Client(mcp) as c:
        tools = await c.list_tools()
        assert [t.name for t in tools.tools] == ["say_hello"]
        result = await c.call_tool("say_hello", {"name": "Leon"})
        assert not result.is_error
        assert result.structured_content["message"] == "Hello, Leon!"


def test_allowed_hosts_from_env():
    from app.main import allowed_hosts_from_env

    assert allowed_hosts_from_env({}) == ["localhost:*", "127.0.0.1:*"]
    # Render's automatic hostname is added.
    hosts = allowed_hosts_from_env({"RENDER_EXTERNAL_HOSTNAME": "todo-widget.onrender.com"})
    assert "todo-widget.onrender.com" in hosts
    # A pasted URL is cleaned up to a bare hostname.
    hosts = allowed_hosts_from_env({"ALLOWED_HOSTS": " https://example.com/ ,other.com"})
    assert hosts[2:] == ["example.com", "other.com"]


def test_health_never_touches_database(client, monkeypatch):
    # Neon sleeps when idle; the keep-warm pings must not wake it.
    # With an unreachable database, /health must still answer instantly.
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody:x@10.255.255.1:1/none")
    assert client.get("/health").json() == {"status": "ok"}
