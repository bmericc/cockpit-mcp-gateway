"""PowerShell commands for cockpit-for-windows stream channels."""
import base64
import json

import fleet_tools
from i18n import t


def powershell(script: str) -> list[str]:
    source = "$ErrorActionPreference='Stop'\n[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)\n" + script
    encoded = base64.b64encode(source.encode("utf-16le")).decode("ascii")
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]


OS = "$os = Get-CimInstance Win32_OperatingSystem\n"
HEALTH = OS + """
$disk = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$($os.SystemDrive)'"
$cpu = (Get-CimInstance Win32_Processor | Measure-Object LoadPercentage -Average).Average
"""
QUERIES = {
    "server_info": OS + """
[pscustomobject]@{hostname=$env:COMPUTERNAME; os=$os.Caption; version=$os.Version;
    build=$os.BuildNumber; uptime_seconds=[long]((Get-Date)-$os.LastBootUpTime).TotalSeconds}
""",
    "fleet_health": HEALTH + """
[pscustomobject]@{cpu_percent=$cpu; system_drive=$os.SystemDrive;
    disk_used_percent=[math]::Round(100*(1-$disk.FreeSpace/$disk.Size),1);
    stopped_auto_services=@(Get-CimInstance Win32_Service -Filter "StartMode='Auto' AND State='Stopped'" |
        Select-Object -ExpandProperty Name)}
""",
    "resource_usage": HEALTH + """
[pscustomobject]@{cpu_percent=$cpu; cpu_count=[Environment]::ProcessorCount;
    memory_total_kib=$os.TotalVisibleMemorySize; memory_free_kib=$os.FreePhysicalMemory;
    system_drive=$os.SystemDrive; disk_bytes=$disk.Size; disk_free_bytes=$disk.FreeSpace}
""",
    "network_info": """
[pscustomobject]@{addresses=@(Get-NetIPAddress | Select-Object InterfaceAlias,IPAddress,PrefixLength);
    routes=@(Get-NetRoute | Select-Object DestinationPrefix,NextHop,InterfaceAlias);
    listeners=@(Get-NetTCPConnection -State Listen | Select-Object LocalAddress,LocalPort,OwningProcess)}
""",
}
ACTIONS = {
    "start": "Start-Service", "stop": "Stop-Service", "restart": "Restart-Service",
    "enable": "Set-Service -StartupType Automatic", "disable": "Set-Service -StartupType Disabled",
}


def query(name: str, args: dict) -> str:
    if name in QUERIES:
        return QUERIES[name]
    if name in ("service_status", "service_action"):
        service = fleet_tools.validate_service(args.get("service"))
        status = (
            f"Get-Service -Name '{service}' | Select-Object Name,DisplayName,"
            "@{n='Startup';e={$_.StartType.ToString()}},@{n='State';e={$_.Status.ToString()}}"
        )
        if name == "service_status":
            return status
        action = args.get("action")
        if action not in ACTIONS:
            raise fleet_tools.ToolInputError(t("Invalid action: {value}", value=repr(action)))
        return f"{ACTIONS[action]} -Name '{service}' -Confirm:$false\n{status}"
    raise fleet_tools.ToolInputError(t("{name} is unavailable on Windows.", name=name))


async def execute(run: fleet_tools.Runner, script: str) -> dict:
    result = await run(script.rstrip() + " | ConvertTo-Json -Compress -Depth 4")
    if result.exit_status != 0:
        raise fleet_tools.ToolInputError(result.stderr.strip() or f"PowerShell exit: {result.exit_status}")
    try:
        data = json.loads(result.stdout.lstrip("\ufeff"))
        if isinstance(data, dict):
            return data
    except ValueError:
        pass
    raise fleet_tools.ToolInputError(t("Invalid PowerShell response."))
