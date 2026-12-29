"""Official SDK MCP client for the intranet HTTP endpoint; inject secrets via protected environment variables."""
from __future__ import annotations

import asyncio
import os
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


class AutomaticToken(httpx.Auth):
    def __init__(self, base: str, key: str):
        self.base, self.key = base, key
        self.token, self.expiry = "", 0
        self.lock = asyncio.Lock()

    async def async_auth_flow(self, request):
        async with self.lock:
            if time.time() >= self.expiry - 30:
                async with httpx.AsyncClient(trust_env=False) as client:
                    response = await client.post(self.base + "/api/v1/token", headers={"Authorization": "Bearer " + self.key})
                    response.raise_for_status()
                    grant = response.json()
                    self.token = grant["access_token"]
                    self.expiry = time.time() + grant["expires_in"]
        request.headers["Authorization"] = "Bearer " + self.token
        yield request


async def main():
    base = os.environ["INSPECTOR_URL"].rstrip("/")
    if not base.startswith("http://"):
        raise ValueError("This intranet deployment uses HTTP only")
    auth = AutomaticToken(base, os.environ["INSPECTOR_API_KEY"])
    async with (
        httpx.AsyncClient(auth=auth, timeout=30, trust_env=False) as http,
        streamable_http_client(base + "/mcp", http_client=http) as streams,
        ClientSession(streams[0], streams[1]) as client,
    ):
        await client.initialize()
        tools = await client.list_tools()
        print("Tools:", ", ".join(tool.name for tool in tools.tools))
        result = await client.call_tool("get_summary", {})
        if result.is_error:
            raise RuntimeError("Business query failed; verify the user's current permissions")
        print("Summary:", result.structured_content)


if __name__ == "__main__":
    asyncio.run(main())
