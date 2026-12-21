"""Check a running server end to end: /health, /api/hello, and the MCP tool.

Usage:
    uv run python scripts/smoke.py http://localhost:8000
    uv run python scripts/smoke.py https://<service>.onrender.com --token <HELLO_TOKEN>

Stands in for MCP Inspector, which needs Node.
"""

import argparse
import asyncio

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client


async def main(base: str, token: str | None) -> None:
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    async with httpx2.AsyncClient(timeout=90) as http:  # 90 s: Render may be waking up
        r = await http.get(f"{base}/health")
        print("GET /health    ", r.status_code, r.text)
        r = await http.get(f"{base}/api/hello", headers=headers)
        print("GET /api/hello ", r.status_code, r.text)

    transport = streamable_http_client(
        f"{base}/mcp", http_client=create_mcp_http_client(headers=headers)
    )
    async with Client(transport) as mcp:
        tools = await mcp.list_tools()
        print("MCP tools      ", [t.name for t in tools.tools])
        result = await mcp.call_tool("say_hello", {"name": "Leon"})
        print("MCP say_hello  ", result.structured_content)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base_url")
    parser.add_argument("--token")
    args = parser.parse_args()
    asyncio.run(main(args.base_url.rstrip("/"), args.token))
