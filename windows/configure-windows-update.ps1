#Requires -Version 5.1
#Requires -RunAsAdministrator
[CmdletBinding(DefaultParameterSetName='Enable')]
param(
    [Parameter(Mandatory,ParameterSetName='Enable')][string]$User,
    [Parameter(Mandatory,ParameterSetName='Remove')][switch]$Remove,
    [ValidateSet('Security','All')][string]$Scope = 'Security'
)
$ErrorActionPreference = 'Stop'
$name = "Cockpit MCP Windows Update $Scope"
$scheduler = New-Object -ComObject Schedule.Service
$scheduler.Connect()
$folder = $scheduler.GetFolder('\')
if ($Remove) {
    $folder.DeleteTask($name, 0)
    return
}
$account = Get-LocalUser -Name $User
if ($account.Name -ne $User -or $account.SID.Value -notmatch '^S-1-5-21-\d+-\d+-\d+-\d+$') {
    throw 'Specify one exact local account name.'
}
# Store the fixed operation inside the task. No remote command, file or URL is accepted.
$operation = {
    $ErrorActionPreference = 'Stop'
    try {
        $session = New-Object -ComObject Microsoft.Update.Session
        $session.ClientApplicationID = 'Cockpit MCP'
        $searcher = $session.CreateUpdateSearcher()
        $searcher.Online = $false
        $criteria = "IsInstalled=0 and IsHidden=0 and Type='Software' and BrowseOnly=0"
        if ($securityOnly) {
            $criteria += " and CategoryIDs contains '0fa1201d-4330-4fa8-8ae9-b877473b6441'"
        }
        $search = $searcher.Search($criteria)
        if ($search.ResultCode -ne 2) { exit 10 }
        $updates = New-Object -ComObject Microsoft.Update.UpdateColl
        $skipped = $false
        foreach ($item in $search.Updates) {
            if (!$item.EulaAccepted -or $item.InstallationBehavior.CanRequestUserInput) {
                $skipped = $true
                continue
            }
            [void]$updates.Add($item)
        }
        if ($updates.Count) {
            $installer = $session.CreateUpdateInstaller()
            if ($installer.IsBusy) { exit 11 }
            if ($installer.RebootRequiredBeforeInstallation) { exit 3010 }
            $downloader = $session.CreateUpdateDownloader()
            $downloader.Updates = $updates
            if ($downloader.Download().ResultCode -ne 2) { exit 12 }
            $installer.Updates = $updates
            $installer.ForceQuiet = $true
            $installer.AllowSourcePrompts = $false
            $result = $installer.Install()
            if ($result.ResultCode -ne 2) { exit 13 }
            if ($result.RebootRequired) { exit 3010 }
        }
        if ($skipped) { exit 14 }
        exit 0
    } catch {
        Write-Error $_ -ErrorAction Continue
        exit 1
    }
}
$code = if ($Scope -eq 'Security') { '$securityOnly = $true' } else { '$securityOnly = $false' }
$encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($code + [Environment]::NewLine + $operation.ToString()))
$task = $scheduler.NewTask(0)
$task.Settings.MultipleInstances = 2
$task.Settings.ExecutionTimeLimit = 'PT0S'
$task.Settings.StopIfGoingOnBatteries = $false
$task.Settings.DisallowStartIfOnBatteries = $false
$action = $task.Actions.Create(0)
$action.Path = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$action.Arguments = "-NoProfile -NonInteractive -EncodedCommand $encoded"
$acl = "D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;GRGX;;;$($account.SID.Value))"
$folder.RegisterTaskDefinition($name, $task, 2, 'SYSTEM', $null, 5, $acl) | Out-Null
