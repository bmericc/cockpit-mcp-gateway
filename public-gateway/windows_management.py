"""Windows management scripts. No user-supplied PowerShell in structured tools."""
import base64
import re

import fleet_tools


DESCRIPTIONS = {
    "scan_updates": "Scan Windows Update online without installing updates.",
    "update_history": "List recent Windows Update operations and result codes.",
    "reboot_required": "Check Windows Update, servicing and pending rename reboot indicators.",
    "antivirus_status": "Check Microsoft Defender status and signature age.",
    "antivirus_scan": "Start a Microsoft Defender quick or full scan on Windows.",
    "driver_info": "List Windows device drivers, providers, versions and signature status.",
    "hardware_info": "Show Windows CPU, motherboard, memory and BIOS inventory.",
    "disk_health": "Show Windows physical disk health and available reliability counters.",
    "bitlocker_status": "Show BitLocker protection and encryption status without recovery material.",
    "device_errors": "List Windows devices with nonzero Configuration Manager error codes.",
    "windows_activation": "Show Windows licensing status without product keys.",
    "installed_software": "List Windows uninstall registry records for the machine and current user.",
    "windows_security_status": "Check Windows firewall, Defender, Secure Boot and TPM status.",
}
PARAMETERS = {
    "scan_updates": {"security_only": {"type": "boolean", "description": "Security updates only"}},
    "antivirus_scan": {"scan_type": {"type": "string", "enum": ["quick", "full"], "default": "quick", "description": "Microsoft Defender scan scope."}},
    "update_history": {"limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20, "description": "Maximum number of recent update records."}},
}
TIMEOUTS = {"antivirus_scan": 3600, "scan_updates": 300, "package_install": 900, "package_remove": 900}

ADMIN_CHECK = """
$principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'An elevated Windows session is required. A limited Cockpit token cannot run administrator commands.'
}
"""

SOFTWARE = r"""
$paths = @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
           'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
           'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*')
$apps = @(Get-ItemProperty -Path $paths -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -and $_.SystemComponent -ne 1 } |
    Select-Object DisplayName,DisplayVersion,Publisher,PSChildName |
    Sort-Object DisplayName,DisplayVersion,PSChildName -Unique)
"""
DEFENDER = """Get-MpComputerStatus | Select-Object AntivirusEnabled,RealTimeProtectionEnabled,
    AMServiceEnabled,AntivirusSignatureAge,AntivirusSignatureVersion,IsTamperProtected,QuickScanAge,FullScanAge"""
STATUS = r"""
$checks = [ordered]@{}
function Check-Component($name, $query) {
    try { $checks[$name] = & $query }
    catch { $checks[$name] = @{error=$_.Exception.Message} }
}
"""
SCRIPTS = {
    "failed_services": r"""
$services = @(Get-CimInstance Win32_Service -Filter "State='Stopped'")
$events = @()
$warning = $null
try {
    $events = @(Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Service Control Manager'
        Id=7000,7001,7009,7011,7022,7023,7024,7031,7034;StartTime=(Get-Date).AddDays(-1)} -MaxEvents 200)
} catch {
    if ($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*') { $warning = $_.Exception.Message }
}
$failed = @(foreach ($service in $services) {
    $event = $events | Where-Object { $_.Properties.Value -contains $service.Name -or
        $_.Properties.Value -contains $service.DisplayName } | Select-Object -First 1
    if ($service.ExitCode -notin 0,1077 -or $event) {
        [pscustomobject]@{name=$service.Name; display_name=$service.DisplayName; exit_code=$service.ExitCode
            event_id=$event.Id; event_time=$(if ($event) {$event.TimeCreated.ToString('o')})}
    }
})
[pscustomobject]@{failed=$failed; event_error=$warning
    stopped_automatic=@($services | Where-Object StartMode -eq Auto | Select-Object -ExpandProperty Name)}
""",
    "reboot_required": r"""
$wu = (New-Object -ComObject Microsoft.Update.SystemInfo).RebootRequired
$cbs = Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending'
$rename = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager').PendingFileRenameOperations
[pscustomobject]@{required=($wu -or $cbs -or [bool]$rename);windows_update=$wu;servicing=$cbs;pending_rename=[bool]$rename}
""",
    "antivirus_status": "[pscustomobject]@{defender=(" + DEFENDER + ")}",
    "windows_security_status": STATUS + """
Check-Component defender { """ + DEFENDER + """ }
Check-Component firewall { @(Get-NetFirewallProfile -PolicyStore ActiveStore | Select-Object Name,@{n='enabled';e={$_.Enabled.ToString()}}) }
Check-Component secure_boot { Confirm-SecureBootUEFI }
Check-Component tpm { Get-Tpm | Select-Object TpmPresent,TpmReady,TpmEnabled }
[pscustomobject]$checks
""",
    "driver_info": """
[pscustomobject]@{drivers=@(Get-CimInstance Win32_PnPSignedDriver |
    Select-Object DeviceName,DeviceClass,DriverProviderName,DriverVersion,InfName,IsSigned)}
""",
    "hardware_info": """
[pscustomobject]@{
    cpu=@(Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors)
    board=@(Get-CimInstance Win32_BaseBoard | Select-Object Manufacturer,Product,Version)
    memory=@(Get-CimInstance Win32_PhysicalMemory | Select-Object DeviceLocator,Capacity,Speed,Manufacturer)
    bios=@(Get-CimInstance Win32_BIOS | Select-Object Manufacturer,SMBIOSBIOSVersion)
}
""",
    "disk_health": """
[pscustomobject]@{disks=@(foreach ($disk in Get-PhysicalDisk) {
    $errorText = $null
    $counters = $null
    try {
        $counters = $disk | Get-StorageReliabilityCounter |
            Select-Object Temperature,Wear,PowerOnHours,ReadErrorsTotal,WriteErrorsTotal
    } catch { $errorText = $_.Exception.Message }
    [pscustomobject]@{name=$disk.FriendlyName;size=$disk.Size;health=$disk.HealthStatus.ToString()
        operational=@($disk.OperationalStatus | ForEach-Object { $_.ToString() });reliability=$counters;error=$errorText}
})}
""",
    "bitlocker_status": """
[pscustomobject]@{volumes=@(Get-BitLockerVolume | Select-Object MountPoint,EncryptionPercentage,
    @{n='status';e={$_.VolumeStatus.ToString()}},@{n='protection';e={$_.ProtectionStatus.ToString()}},
    @{n='method';e={$_.EncryptionMethod.ToString()}})}
""",
    "device_errors": """
[pscustomobject]@{devices=@(Get-CimInstance Win32_PnPEntity -Filter 'ConfigManagerErrorCode <> 0' |
    Select-Object Name,PNPClass,Status,ConfigManagerErrorCode)}
""",
    "windows_activation": """
[pscustomobject]@{licenses=@(Get-CimInstance SoftwareLicensingProduct -Filter "ApplicationID='55c92734-d682-4d71-983e-d6ec3f16059f' AND PartialProductKey IS NOT NULL" |
    Select-Object Name,Description,LicenseStatus,@{n='activated';e={$_.LicenseStatus -eq 1}})}
""",
    "installed_software": SOFTWARE + "[pscustomobject]@{software=$apps}",
}


def history(args):
    limit = fleet_tools.clamp_int(args.get("limit"), 20, 1, 200)
    return f"""
$searcher = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher()
$count = [Math]::Min([int]$searcher.GetTotalHistoryCount(), {limit})
$entries = @()
if ($count) {{
    $entries = @(foreach ($entry in $searcher.QueryHistory(0,$count)) {{
        [pscustomobject]@{{date=$entry.Date.ToString('o');title=$entry.Title;operation=$entry.Operation
            result=$entry.ResultCode;hresult=$entry.HResult}}
    }})
}}
[pscustomobject]@{{history=$entries}}
"""


def antivirus_scan(args):
    kind = args.get("scan_type", "quick")
    if kind not in ("quick", "full"):
        raise fleet_tools.ToolInputError("Expected quick or full.")
    return f"""
Start-MpScan -ScanType {kind.title()}Scan | Out-Null
[pscustomobject]@{{status='completed';scan_type='{kind}'}}
"""


def package_info(args):
    name = args.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 200 or "\0" in name:
        raise fleet_tools.ToolInputError("Expected an application name or WinGet ID.")
    text = base64.b64encode(name.encode()).decode()
    return SOFTWARE + f"""
$name = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{text}'))
$matchesByName = @($apps | Where-Object {{ $_.DisplayName -eq $name -or $_.PSChildName -eq $name }})
$winget = Get-Command winget.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
$details = $null
$code = $null
if ($winget -and $name -match '^[a-zA-Z0-9][a-zA-Z0-9_.+-]*$') {{
    $details = (& $winget.Source list --id $name --exact --source winget --disable-interactivity | Out-String).Trim()
    $code = $LASTEXITCODE
}}
[pscustomobject]@{{name=$name;registry=$matchesByName;winget=$details;winget_exit=$code
    installed=$(if ($matchesByName.Count -or $code -eq 0) {{$true}} elseif ($code -eq -1978335212) {{$false}})}}
"""


def package_change(name, args):
    packages = fleet_tools.validate_packages(args.get("names"))
    if len(packages) > 20 or not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*", item) for item in packages):
        raise fleet_tools.ToolInputError("Expected 1 to 20 exact WinGet IDs.")
    ids = ", ".join(f"'{item}'" for item in dict.fromkeys(packages))
    action = "install" if name == "package_install" else "uninstall"
    return f"""
$winget = Get-Command winget.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1
$results = @(foreach ($id in @({ids})) {{
    $output = & $winget.Source {action} --id $id --exact --source winget --silent --disable-interactivity
    $code = $LASTEXITCODE
    [pscustomobject]@{{id=$id; exit_code=$code; success=($code -eq 0); output=($output | Select-Object -Last 8 | Out-String).Trim()}}
}})
[pscustomobject]@{{action='{action}';results=$results;success=(@($results | Where-Object {{!$_.success}}).Count -eq 0)}}
"""


def firewall(args):
    action, port, service = fleet_tools._firewall_request(args)
    if service:
        port = {"http": "80/tcp", "https": "443/tcp", "ssh": "22/tcp", "rdp": "3389/tcp"}.get(service)
        if not port:
            raise fleet_tools.ToolInputError("Use port/protocol or http, https, ssh, rdp.")
    ports, protocol = port.split("/")
    if int(ports.split("-")[0]) > int(ports.split("-")[-1]):
        raise fleet_tools.ToolInputError("Invalid port range.")
    rule = f"Cockpit-MCP-{protocol}-{ports}"
    change = (f"New-NetFirewallRule -Name '{rule}' -DisplayName '{rule}' -Group 'Cockpit MCP' "
              f"-Direction Inbound -Action Allow -Protocol {protocol} -LocalPort '{ports}' "
              "-Profile Domain,Private -RemoteAddress LocalSubnet | Out-Null" if action == "add" else
              f"Get-NetFirewallRule -Name '{rule}' -ErrorAction Stop | ForEach-Object {{ if ($_.Group -ne 'Cockpit MCP') {{ throw 'Not a managed rule.' }}; $_ | Remove-NetFirewallRule -Confirm:$false }}")
    return ADMIN_CHECK + change + f"\n[pscustomobject]@{{name='{rule}';action='{action}';scope='LocalSubnet'}}"
