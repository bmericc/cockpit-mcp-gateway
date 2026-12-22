"""PowerShell commands for cockpit-for-windows stream channels."""
import base64
import json
import re
from datetime import datetime

import fleet_tools
import windows_management as management
from i18n import t


def powershell(script: str) -> list[str]:
    source = "$ErrorActionPreference='Stop'\n$ProgressPreference='SilentlyContinue'\n[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)\n" + script
    encoded = base64.b64encode(source.encode("utf-16le")).decode("ascii")
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]


OS = "$os = Get-CimInstance Win32_OperatingSystem\n"
HEALTH = OS + """
$disk = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$($os.SystemDrive)'"
$cpu = (Get-CimInstance Win32_Processor | Measure-Object LoadPercentage -Average).Average
"""
QUERIES = {
    "cockpit_info": r"""
$svc = Get-CimInstance Win32_Service -Filter "Name='cockpit-ws' OR Name='Cockpit'" |
    Sort-Object { $_.State -eq 'Running' } -Descending | Select-Object -First 1
$exe = $null
if ($svc.PathName -match '^"?(.+?\.exe)"?(?:\s|$)') { $exe = $Matches[1] }
if (!$exe) { $exe = (Get-Process -Name Cockpit.Windows.Ws -ErrorAction SilentlyContinue | Select-Object -First 1).Path }
$version = $null
if ($exe -and $exe -match '(^|[\\/])Cockpit\.Windows\.Ws\.exe$') {
    $version = (Get-Item -LiteralPath $exe -ErrorAction SilentlyContinue).VersionInfo.ProductVersion
}
[pscustomobject]@{component='Cockpit.Windows.Ws'; version=$version; service=$svc.Name; state=$svc.State}
""",
    "firewall_status": """
$profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore |
    Select-Object Name,@{n='enabled';e={$_.Enabled.ToString()}},@{n='inbound';e={$_.DefaultInboundAction.ToString()}},@{n='outbound';e={$_.DefaultOutboundAction.ToString()}})
$rules = @()
$count = $null
$warning = $null
try {
    $rules = @(Get-NetFirewallRule -PolicyStore ActiveStore -Enabled True |
    Select-Object DisplayName,@{n='direction';e={$_.Direction.ToString()}},@{n='action';e={$_.Action.ToString()}},@{n='profile';e={$_.Profile.ToString()}})
    $count = $rules.Count
} catch {
    $warning = $_.Exception.Message
}
[pscustomobject]@{profiles=$profiles; rule_count=$count; rules_error=$warning; rules=@($rules | Select-Object -First 100)}
""",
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


def log_query(args: dict) -> str:
    lines = fleet_tools.clamp_int(args.get("lines"), 100, 1, 1000)
    priority = args.get("priority", "debug")
    if priority not in fleet_tools.LOG_PRIORITIES:
        raise fleet_tools.ToolInputError(t("Invalid priority: {value}", value=repr(priority)))
    level = (1, 1, 1, 2, 3, 4, 4, 5)[fleet_tools.LOG_PRIORITIES.index(priority)]
    grep = args.get("grep", "")
    if not isinstance(grep, str) or len(grep) > 200:
        raise fleet_tools.ToolInputError(t("The grep expression may be at most 200 characters."))
    filters = ["$filter = @{LogName=@('System','Application')}"]
    if level < 5:
        filters.append(f"$filter.Level = [int[]](1..{level})")
    if args.get("since"):
        since = fleet_tools.validate_since(args["since"])
        relative = re.fullmatch(r"(\d{1,6}) (minute|hour|day)s? ago", since, re.I)
        if relative:
            start = f"(Get-Date).Add{relative[2]}s(-{int(relative[1])})"
        elif since.lower() in ("today", "yesterday"):
            start = "[datetime]::Today" + (".AddDays(-1)" if since.lower() == "yesterday" else "")
        else:
            try:
                start = f"[datetime]'{datetime.fromisoformat(since).isoformat()}'"
            except ValueError:
                raise fleet_tools.ToolInputError(f"Invalid Windows start time: {since}") from None
        filters.append(f"$filter.StartTime = {start}")
    # Encode untrusted text as data, including PowerShell smart quotes.
    for key, value in (("unit", args.get("unit", "")), ("pattern", grep)):
        encoded = base64.b64encode(value.encode()).decode()
        filters.append(f"${key} = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}'))")
    return "\n".join(filters) + f"""
$rx = [regex]::new($pattern, 'IgnoreCase', [timespan]::FromMilliseconds(100))
$events = @()
try {{
    $events = @(Get-WinEvent -FilterHashtable $filter -ErrorAction Stop |
        Where-Object {{ (!$unit -or $_.ProviderName -eq $unit -or $_.Properties.Value -contains $unit) -and
                       (!$pattern -or $rx.IsMatch([string]$_.Message)) }} |
        Select-Object -First {lines} -Property @{{n='time';e={{$_.TimeCreated.ToString('o')}}}},LogName,ProviderName,Id,LevelDisplayName,Message)
}} catch {{
    if ($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*') {{ throw }}
}}
[pscustomobject]@{{events=$events}}
"""


def process_query(args: dict) -> str:
    order = args.get("sort_by", "cpu")
    if order not in ("cpu", "mem"):
        raise fleet_tools.ToolInputError(t("Invalid sort order: {value}", value=repr(order)))
    limit = fleet_tools.clamp_int(args.get("limit"), 10, 1, 50)
    return OS + f"""
$before = @{{}}
$timer = [Diagnostics.Stopwatch]::StartNew()
Get-Process | ForEach-Object {{ $before[$_.Id] = $_.CPU }}
Start-Sleep -Milliseconds 500
$after = Get-Process
$scale = 100 / ($timer.Elapsed.TotalSeconds * [Environment]::ProcessorCount)
$items = @($after | Where-Object {{ $_.Id -gt 0 }} | ForEach-Object {{
    $cpu = $null
    if ($null -ne $before[$_.Id] -and $null -ne $_.CPU) {{
        $cpu = [math]::Round([math]::Max(0.0, ($_.CPU - $before[$_.Id]) * $scale), 2)
    }}
    [pscustomobject]@{{pid=$_.Id; command=$_.ProcessName; rss_kb=[long]($_.WorkingSet64 / 1KB);
        cpu_percent=$cpu; mem_percent=[math]::Round($_.WorkingSet64 / 1KB * 100 / $os.TotalVisibleMemorySize, 2)}}
}} | Sort-Object {"cpu_percent" if order == "cpu" else "rss_kb"} -Descending | Select-Object -First {limit})
[pscustomobject]@{{sort_by='{order}'; processes=$items}}
"""


def update_task(args: dict) -> str:
    scope = "Security" if args.get("security_only") else "All"
    return rf"""
$taskName = 'Cockpit MCP Windows Update {scope}'
$task = $null
try {{
    $scheduler = New-Object -ComObject Schedule.Service
    $scheduler.Connect()
    $task = $scheduler.GetFolder('\').GetTask($taskName)
}} catch {{
    # Listing updates must also work without delegated installation rights.
}}
"""


def install_query(args: dict) -> str:
    return update_task(args) + """
if (!$task -or !$task.Enabled) {
    throw "Missing or inaccessible task '$taskName'. Ask an administrator to run configure-windows-update.ps1 for this account and scope."
}
$status = 'already_running'
$instance = $null
if ($task.State -notin 2,4) {
    $instance = $task.Run($null).InstanceGuid
    $status = 'submitted'
}
[pscustomobject]@{task=$taskName; status=$status; instance=$instance}
"""


def update_query(args: dict, online: bool = False) -> str:
    source = "Windows Update (online)" if online else "Windows Update (local cache)"
    criteria = "IsInstalled=0 and IsHidden=0"
    if args.get("security_only"):
        criteria += " and CategoryIDs contains '0fa1201d-4330-4fa8-8ae9-b877473b6441'"
    return update_task(args) + f"""
$searcher = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher()
$searcher.Online = {"$true" if online else "$false"}
$result = $searcher.Search("{criteria}")
if ($result.ResultCode -ne 2) {{ throw "Windows Update search failed ($($result.ResultCode))" }}
$installation = if ($task) {{
    [pscustomobject]@{{task=$taskName; enabled=$task.Enabled; running=($task.State -in 2,4)
        last_run=$task.LastRunTime.ToString('o'); last_result=$task.LastTaskResult
        reboot_required=($task.LastTaskResult -eq 3010)}}
}}
[pscustomobject]@{{source='{source}'; installation=$installation; updates=@(
    foreach ($update in $result.Updates) {{
        [pscustomobject]@{{title=$update.Title; kb=@($update.KBArticleIDs); severity=$update.MsrcSeverity}}
    }}
)}}
"""


def query(name: str, args: dict) -> str:
    if name in management.SCRIPTS:
        return management.SCRIPTS[name]
    if name == "scan_updates":
        return update_query(args, online=True)
    if name == "update_history":
        return management.history(args)
    if name == "antivirus_scan":
        return management.antivirus_scan(args)
    if name == "package_info":
        return management.package_info(args)
    if name in ("package_install", "package_remove"):
        return management.package_change(name, args)
    if name == "firewall_rule":
        return management.firewall(args)
    if name == "read_logs":
        return log_query(args)
    if name == "top_processes":
        return process_query(args)
    if name == "available_updates":
        return update_query(args)
    if name == "install_updates":
        return install_query(args)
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


async def execute(run: fleet_tools.Runner, script: str, timeout: int | None = None) -> dict:
    # The Windows gateway may only forward stdout. Keep structured errors visible.
    command = ("try {\n" + script.rstrip() + " | ConvertTo-Json -Compress -Depth 5\n"
               "} catch { [pscustomobject]@{cockpit_error=$_.Exception.Message} | ConvertTo-Json -Compress }")
    result = await run(command, timeout=timeout) if timeout else await run(command)
    if result.exit_status != 0:
        raise fleet_tools.ToolInputError(result.stderr.strip() or f"PowerShell exit: {result.exit_status}")
    try:
        data = json.loads(result.stdout.lstrip("\ufeff"))
        if isinstance(data, dict):
            if "cockpit_error" in data:
                raise fleet_tools.ToolInputError(data["cockpit_error"])
            return data
    except json.JSONDecodeError:
        pass
    raise fleet_tools.ToolInputError(t("Invalid PowerShell response."))
