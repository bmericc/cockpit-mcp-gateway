"""MCP tool definitions shared by HTTP and the read-only stdio client."""
import mcp.types as types

import fleet_tools
import windows_management
from i18n import t


async def windows_only(run, args):
    raise fleet_tools.ToolInputError(t("This tool requires a Windows server."))


WINDOWS_TOOLS = {
    name: fleet_tools.ToolSpec(name, description, windows_management.PARAMETERS.get(name, {}),
                               windows_only, read_only=name != "antivirus_scan")
    for name, description in windows_management.DESCRIPTIONS.items()
}


def server_name_prop() -> dict:
    return {"server_name": {"type": "string", "description": t("Registered server name (e.g. prod-db)")}}

def tools_for(*, read_only: bool) -> list[types.Tool]:
    tools = [
        types.Tool(
            name="list_servers",
            description=t("Lists registered servers without passwords. Use a returned name as server_name for single-host tools."),
            inputSchema={"type": "object", "properties": {}},
            annotations=types.ToolAnnotations(readOnlyHint=True, openWorldHint=False),
        ),
        types.Tool(
            name="fleet_health",
            description=t("Collects a load, failed-service and root-disk-usage summary from all registered servers in parallel."),
            inputSchema={"type": "object", "properties": {}},
            annotations=types.ToolAnnotations(readOnlyHint=True, openWorldHint=True),
        ),
        *[spec.to_tool() for spec in (*fleet_tools.TOOLS, *WINDOWS_TOOLS.values()) if not read_only or spec.read_only],
    ]
    if read_only:
        return tools
    return [
        *tools,
        types.Tool(
            name="run_remote_command",
            description=t(
                "Runs a Linux command or Windows PowerShell script on a registered server. Prefer a purpose-built tool when one exists. "
                "Windows as_root requires an already elevated Cockpit session. Linux supports SSH fallback."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    **server_name_prop(),
                    "command": {"type": "string", "description": t("Linux command or Windows PowerShell script")},
                    "as_root": {"type": "boolean", "default": False, "description": t("Run with administrator privileges (Cockpit superuser / sudo -n over SSH)")},
                    "confirm": {"type": "boolean", "default": False, "description": t("Set to true to actually run the command. Otherwise only what would be run is shown.")},
                },
                "required": ["server_name", "command"]
            },
            annotations=types.ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True),
        ),
    ]
