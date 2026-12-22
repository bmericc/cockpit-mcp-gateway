"""Read-only stdio bridge to an authenticated Cockpit MCP Gateway over HTTPS."""
import asyncio
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
from mcp.server import Server
from mcp.server.stdio import stdio_server

from tool_catalog import tools_for


async def list_tools(ctx, params):
    return types.ListToolsResult(tools=tools_for(read_only=True))


def error(message):
    return types.CallToolResult(content=[types.TextContent(type="text", text=message)], is_error=True)


async def forward(url, token, name, arguments):
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx2.AsyncClient(headers=headers, trust_env=False, timeout=310) as http:
        async with streamable_http_client(url, http_client=http) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                return await session.call_tool(name, arguments)


async def call_tool(ctx, params):
    if params.name not in {tool.name for tool in tools_for(read_only=True)}:
        return error("Only read-only Cockpit tools are available.")
    url = os.getenv("COCKPIT_GATEWAY_URL", "")
    token = os.getenv("COCKPIT_GATEWAY_TOKEN", "")
    try:
        endpoint = urlsplit(url)
        if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None
                or endpoint.query or endpoint.fragment or not endpoint.path.endswith("/mcp") or not token):
            return error("Set COCKPIT_GATEWAY_URL to the HTTPS /mcp endpoint and COCKPIT_GATEWAY_TOKEN to an OAuth access token.")
        return await forward(url, token, params.name, params.arguments or {})
    except Exception:
        return error("Gateway request failed. Check connectivity, TLS and OAuth token expiry.")


async def main():
    version = Path(__file__).with_name("VERSION").read_text(encoding="utf-8").strip()
    server = Server("cockpit-mcp-gateway-read-only", version=version,
                    on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
