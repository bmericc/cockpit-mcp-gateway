# Test the operation in isolation. Never run registration or Windows Update COM calls.
$ErrorActionPreference = 'Stop'
$source = Get-Content (Join-Path $PSScriptRoot 'configure-windows-update.ps1') -Raw
$assignment = [scriptblock]::Create($source).Ast.Find({
    param($node)
    $node -is [Management.Automation.Language.AssignmentStatementAst] -and $node.Left.Extent.Text -eq '$operation'
}, $true)
$worker = $assignment.Right.Extent.Text.Trim()
if (!$worker.StartsWith('{') -or !$worker.EndsWith('}')) { throw 'Missing operation' }
$body = $worker.Substring(1, $worker.Length - 2)
$body = $body.Replace('New-Object -ComObject Microsoft.Update.Session', '$fakeSession')
$body = $body.Replace('New-Object -ComObject Microsoft.Update.UpdateColl', '[Collections.ArrayList]::new()')
if ($body -match 'New-Object|ComObject|Schedule.Service|RegisterTask') { throw 'Unexpected external dependency' }
$test = [scriptblock]::Create(($body -replace '\bexit (\d+)', 'return $1'))

$fakeSession = [pscustomobject]@{ClientApplicationID='';Online=$true;IsBusy=$false;RebootRequiredBeforeInstallation=$false;ForceQuiet=$false;AllowSourcePrompts=$true;Updates=$null}
foreach($m in 'CreateUpdateSearcher','CreateUpdateInstaller','CreateUpdateDownloader'){
 $fakeSession | Add-Member ScriptMethod $m {return $this}
}
$fakeSession | Add-Member ScriptMethod Search {
 param($criteria)
 if((($criteria -match 'CategoryIDs') -ne $securityOnly) -or $this.Online){throw 'wrong search'}
 [pscustomobject]@{ResultCode=$(if($case -eq 10){3}else{2});Updates=@([pscustomobject]@{EulaAccepted=($case -ne 14);InstallationBehavior=@{CanRequestUserInput=$false}})}
}
$fakeSession | Add-Member ScriptMethod Download {
 [pscustomobject]@{ResultCode=$(if($case -eq 12){4}else{2})}
}
$fakeSession | Add-Member ScriptMethod Install {
 if(!$this.ForceQuiet -or $this.AllowSourcePrompts -or !$this.Updates.Count){throw 'interactive'}
 [pscustomobject]@{ResultCode=$(if($case -eq 13){3}else{2});RebootRequired=($case -eq 3010)}
}

foreach ($securityOnly in $true, $false) {
    foreach ($case in 0,10,11,12,13,14,3010) {
        $fakeSession.IsBusy = $case -eq 11
        $result = & $test
        if ($result -ne $case) { throw "Expected $case, received $result" }
    }
}
Write-Host 'Windows Update worker fixtures passed.'
