<#
.SYNOPSIS
  The test PC's updater (1.0.0): installs a new published image when the dashboard asks for one.

.DESCRIPTION
  The dashboard never touches Docker. When an admin approves an update - or the Admin page is set to install
  updates automatically - it writes updates\update-request.json in this folder (the app's /data/updates).
  This script, run by a Windows scheduled task while you are signed in, picks it up:

    1. checks the request (a version like 1.2.3, nothing else is taken from it)
    2. sets the image tag in .env, runs docker compose pull app and docker compose up -d app
    3. waits for the app's health check (up to 3 minutes)
    4. healthy: done. Not healthy, or a step failed: puts the previous tag back and starts that again
    5. writes updates\update-result.json, which the dashboard shows as an Events line and a banner

  Run once, in Windows PowerShell, in the folder with compose.yaml:
    powershell -ExecutionPolicy Bypass -File .\compose-updater.ps1 -Install
  That registers the scheduled task (at sign-in), tells the dashboard the updater is there (.env
  SW_UPDATER=host) and restarts the app once. -Uninstall removes the task. -Once handles one request and stops
  (for a test).
#>
param(
    [switch]$Install,
    [switch]$Uninstall,
    [switch]$Once,
    [string]$Folder = $PSScriptRoot,
    [int]$HealthSeconds = 180,
    [string]$Docker = "docker"
)

$ErrorActionPreference = "Stop"
$TaskName = "Dashboard updater"
$Updates = Join-Path $Folder "updates"
$RequestFile = Join-Path $Updates "update-request.json"
$StatusFile = Join-Path $Updates "update-status.json"
$ResultFile = Join-Path $Updates "update-result.json"
$EnvFile = Join-Path $Folder ".env"
$Utf8 = New-Object System.Text.UTF8Encoding $false     # no BOM

function Write-JsonFile([string]$Path, $Object) {
    $tmp = "$Path.tmp"
    [System.IO.File]::WriteAllText($tmp, ($Object | ConvertTo-Json -Depth 5), $Utf8)
    Move-Item -Force $tmp $Path
}

function Get-EnvValue([string]$Name) {
    if (-not (Test-Path $EnvFile)) { return "" }
    foreach ($line in [System.IO.File]::ReadAllLines($EnvFile)) {
        if ($line -match "^\s*$Name\s*=(.*)$") { return $Matches[1].Trim() }
    }
    return ""
}

function Set-EnvValue([string]$Name, [string]$Value) {
    $lines = @()
    if (Test-Path $EnvFile) { $lines = [System.IO.File]::ReadAllLines($EnvFile) }
    $done = $false
    $out = foreach ($line in $lines) {
        if ($line -match "^\s*$Name\s*=") { "$Name=$Value"; $done = $true } else { $line }
    }
    if (-not $done) { $out = @($out) + "$Name=$Value" }
    [System.IO.File]::WriteAllLines($EnvFile, [string[]]$out, $Utf8)
}

function Invoke-Compose([string[]]$ComposeArgs) {
    Push-Location $Folder
    try {
        & $Docker compose @ComposeArgs | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "docker compose $($ComposeArgs -join ' ') failed (exit $LASTEXITCODE)" }
    } finally { Pop-Location }
}

function Get-AppHealth {
    Push-Location $Folder
    try {
        $id = (& $Docker compose ps -q app | Select-Object -First 1)
        if (-not $id) { return "missing" }
        return ((& $Docker inspect --format "{{.State.Health.Status}}" $id) | Select-Object -First 1)
    } finally { Pop-Location }
}

function Wait-Healthy {
    $until = (Get-Date).AddSeconds($HealthSeconds)
    while ((Get-Date) -lt $until) {
        $h = Get-AppHealth
        if ($h -eq "healthy") { return $true }
        Start-Sleep -Seconds 5
    }
    return $false
}

function Invoke-Request {
    if (-not (Test-Path $RequestFile)) { return $false }
    $req = $null
    try { $req = [System.IO.File]::ReadAllText($RequestFile) | ConvertFrom-Json } catch { $req = $null }
    Remove-Item -Force $RequestFile -ErrorAction SilentlyContinue
    $rid = if ($req) { [string]$req.request_id } else { "" }
    $version = if ($req) { [string]$req.version } else { "" }
    $result = @{ request_id = $rid; version = $version; previous = $(if ($req) { [string]$req.current } else { "" });
                 finished_at = 0; warnings = @() }
    if (-not $req -or $rid -notmatch '^[0-9a-f]{8,32}$' -or $version -notmatch '^\d+\.\d+\.\d+$' -or $req.kind -ne "image") {
        $result.outcome = "rejected"; $result.message = "not a request this updater takes (an image version like 1.2.3)"
        $result.finished_at = [double][DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        Write-JsonFile $ResultFile $result
        return $true
    }
    Write-JsonFile $StatusFile @{ request_id = $rid; message = "Installing $version - the dashboard restarts and reconnects by itself." }
    $previousTag = Get-EnvValue "SW_TAG"
    try {
        Set-EnvValue "SW_TAG" $version
        Invoke-Compose @("pull", "app")
        Invoke-Compose @("up", "-d", "app")
        if (-not (Wait-Healthy)) { throw "the new version did not become healthy within $HealthSeconds s" }
        $result.outcome = "installed"; $result.message = "pulled and started; the health check passed"
    } catch {
        $why = $_.Exception.Message
        try {
            Set-EnvValue "SW_TAG" $previousTag
            Invoke-Compose @("up", "-d", "app")
            $result.outcome = "rolled_back"; $result.message = $why
        } catch {
            $result.outcome = "failed"; $result.message = "$why; going back failed too: $($_.Exception.Message)"
        }
    }
    $result.finished_at = [double][DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
    Write-JsonFile $ResultFile $result
    return $true
}

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Set-EnvValue "SW_UPDATER" ""
    Invoke-Compose @("up", "-d", "app")
    Write-Host "The updater is removed; updates are manual again (docker compose pull, docker compose up -d)."
    return
}

if ($Install) {
    New-Item -ItemType Directory -Force $Updates | Out-Null
    $arg = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Folder `"$Folder`""
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arg
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Set-EnvValue "SW_UPDATER" "host"
    Invoke-Compose @("up", "-d", "app")
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "The updater is installed and running. Choose how often to check on the dashboard's Admin page."
    return
}

New-Item -ItemType Directory -Force $Updates | Out-Null
if ($Once) { [void](Invoke-Request); return }
while ($true) {
    try { [void](Invoke-Request) } catch { Write-Warning $_.Exception.Message }
    Start-Sleep -Seconds 15
}
