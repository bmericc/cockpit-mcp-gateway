import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

import stdio_client
from tool_catalog import tools_for


def test_catalog():
    tools = tools_for(read_only=False)
    assert len(tools) == len({tool.name for tool in tools})
    for tool in tools:
        assert tool.description
        for prop in tool.input_schema["properties"].values():
            assert prop["description"]
    assert {tool.name for tool in tools_for(read_only=True)} == {
        tool.name for tool in tools if tool.annotations.read_only_hint
    }


@pytest.mark.anyio
async def test_stdio_without_credentials(tmp_path):
    script = Path(stdio_client.__file__).resolve()
    config = StdioServerParameters(command=sys.executable, args=[str(script)], cwd=str(tmp_path), env={})
    async with Client(config) as client:
        tools = (await client.list_tools()).tools
        assert "list_servers" in {tool.name for tool in tools}
        assert all(tool.annotations.read_only_hint for tool in tools)
        result = await client.call_tool("list_servers", {})
        assert result.is_error and "COCKPIT_GATEWAY_URL" in result.content[0].text
    assert not (tmp_path / "data").exists()


@pytest.mark.anyio
@pytest.mark.parametrize("url", ["http://host/mcp", "https://u:p@host/mcp", "https://host/mcp?token=x"])
async def test_reject_unsafe_endpoint(monkeypatch, url):
    from mcp import types

    monkeypatch.setenv("COCKPIT_GATEWAY_URL", url)
    monkeypatch.setenv("COCKPIT_GATEWAY_TOKEN", "test-token")
    result = await stdio_client.call_tool(None, types.CallToolRequestParams(name="list_servers"))
    assert result.is_error and "COCKPIT_GATEWAY_URL" in result.content[0].text
