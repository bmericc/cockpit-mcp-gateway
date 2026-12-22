from contextlib import asynccontextmanager
from types import SimpleNamespace

import connections
import mcp_gateway
import settings
import pytest

import fleet_tools
import windows_tools


def test_process_order_and_limit():
    script = windows_tools.query("top_processes", {"sort_by": "mem", "limit": 999})
    assert "Sort-Object rss_kb -Descending | Select-Object -First 50" in script
    with pytest.raises(fleet_tools.ToolInputError):
        windows_tools.query("top_processes", {"sort_by": "cpu; exit"})


def test_update_classification():
    assert "CategoryIDs" not in windows_tools.query("available_updates", {})
    assert "CategoryIDs contains" in windows_tools.query("available_updates", {"security_only": True})


def test_event_filters_are_data():
    value = "’ ; Write-Output 123; #"
    script = windows_tools.query("read_logs", {
        "unit": value, "grep": value, "priority": "err", "since": "2 hours ago", "lines": 5000,
    })
    assert value not in script
    assert "1..2" in script and "Addhours(-2)" in script and "-First 1000" in script
    for args in ({"grep": "x" * 201}, {"since": "bad date"}, {"priority": "oops"}):
        with pytest.raises(fleet_tools.ToolInputError):
            windows_tools.query("read_logs", args)


@pytest.mark.anyio
@pytest.mark.parametrize("security,scope", [(True, "Security"), (False, "All")])
async def test_windows_install(servers_file, monkeypatch, security, scope):
    servers_file({"win": {"platform": "windows", "name": "win"}})
    args = {"server_name": "win", "security_only": security}
    calls = []

    @asynccontextmanager
    async def runner(cfg):
        async def run(script):
            calls.append(script)
            return SimpleNamespace(exit_status=0, stdout='{"status":"submitted"}')
        yield run, {}

    monkeypatch.setattr(connections, "open_runner", runner)
    name = "Cockpit MCP Windows Update " + scope
    preview, status = await mcp_gateway._call_tool("install_updates", args)
    assert status == "preview" and name in preview[0].text and not calls
    args["confirm"] = True
    monkeypatch.setattr(settings, "READ_ONLY", True)
    _, status = await mcp_gateway._call_tool("install_updates", args)
    assert status == "error" and not calls
    monkeypatch.setattr(settings, "READ_ONLY", False)
    result, status = await mcp_gateway._call_tool("install_updates", args)
    assert status == "ok" and "submitted" in result[0].text
    assert len(calls) == 1 and name in calls[0] and "$task.Run($null)" in calls[0]
    assert "already_running" in calls[0] and "configure-windows-update.ps1" in calls[0]
    query = windows_tools.query("available_updates", args)
    assert name in query and "reboot_required" in query and ".Run(" not in query


@pytest.mark.anyio
async def test_windows_only_registry(servers_file, monkeypatch):
    from windows_management import DESCRIPTIONS
    assert len(DESCRIPTIONS) == 13
    servers_file({"linux": {"name": "linux"}, "win": {"name": "win", "platform": "windows"}})
    tools = {tool.name: tool for tool in await mcp_gateway.handle_list_tools()}
    for name in DESCRIPTIONS:
        assert tools[name].annotations.read_only_hint == (name != "antivirus_scan")
        assert windows_tools.query(name, {}).strip()
        with pytest.raises(ValueError, match="Windows server"):
            await mcp_gateway._call_tool(name, {"server_name": "linux"})
    for name, args in [
        ("antivirus_scan", {"scan_type": "full"}),
        ("firewall_rule", {"action": "add", "port": "8080/tcp"}),
        ("package_install", {"names": ["Vendor.Product"]}),
        ("package_remove", {"names": ["Vendor.Product"]}),
    ]:
        _, status = await mcp_gateway._call_tool(name, dict(args, server_name="win"))
        assert status == "preview"
    monkeypatch.setattr(settings, "READ_ONLY", True)
    allowed = {tool.name for tool in await mcp_gateway.handle_list_tools()}
    assert "antivirus_status" in allowed and "antivirus_scan" not in allowed


def test_windows_inventory_and_changes():
    query = windows_tools.query
    assert "$searcher.Online = $true" in query("scan_updates", {})
    assert "$searcher.Online = $false" in query("available_updates", {})
    assert "CategoryIDs contains" in query("scan_updates", {"security_only": True})
    assert "Get-WinEvent" in query("failed_services", {})
    assert "KeyProtector" not in query("bitlocker_status", {})
    assert "Select-Object Name,Description,LicenseStatus" in query("windows_activation", {})
    assert "FullScan" in query("antivirus_scan", {"scan_type": "full"})
    assert "LocalSubnet" in query("firewall_rule", {"action": "add", "port": "8000-8010/tcp"})
    assert "Not a managed rule" in query("firewall_rule", {"action": "remove", "service": "https"})
    assert "uninstall --id" in query("package_remove", {"names": ["Vendor.App"]})
    assert "install --id" in query("package_install", {"names": ["Vendor.App"]})
    assert "a'; whoami" not in query("package_info", {"name": "a'; whoami"})
    for name, args in [
        ("package_remove", {"names": ["--all"]}),
        ("package_install", {"names": ["bad; cmd"]}),
        ("package_install", {"names": []}),
        ("firewall_rule", {"action": "add", "port": "50-10/tcp"}),
        ("firewall_rule", {"action": "remove", "port": "90/tcp;cmd"}),
        ("antivirus_scan", {"scan_type": "quick;cmd"}),
    ]:
        with pytest.raises(fleet_tools.ToolInputError):
            query(name, args)


@pytest.mark.anyio
async def test_structured_windows_error():
    async def run(command):
        return SimpleNamespace(exit_status=0, stdout='{"cockpit_error":"Access denied"}')
    with pytest.raises(fleet_tools.ToolInputError, match="Access denied"):
        await windows_tools.execute(run, "throw 'Access denied'")
