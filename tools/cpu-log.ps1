# SiteWatch's container CPU and RAM every few seconds, to a CSV - run it on the server (the test PC) while
# loadtest.py runs from another PC. Stops after -Minutes, or with Ctrl+C. Only reads "docker stats".
#
#   powershell -ExecutionPolicy Bypass -File .\cpu-log.ps1 -Minutes 6
#
# The file (cpu_<date_time>.csv, next to this script unless -Out says otherwise) has one row per container
# per reading: time, container, cpu_pct (100 = one core), ram_mb. Times are this PC's clock.
param(
    [double]$Minutes = 0,
    [int]$Every = 5,
    [string]$Out = ""
)

if (-not $Out) { $Out = Join-Path $PSScriptRoot ("cpu_" + (Get-Date -Format "yyyy-MM-dd_HHmmss") + ".csv") }
$Out = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out)    # .NET needs a full path
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Write-Host "docker is not on this PC's PATH"; exit 1 }

function ConvertTo-MB([string]$text) {
    $t = $text.Trim()
    $units = [ordered]@{ "KiB" = 1 / 1024; "MiB" = 1; "GiB" = 1024; "kB" = 1 / 1000; "MB" = 1; "GB" = 1000; "B" = 1 / 1048576 }
    foreach ($u in $units.Keys) {
        if ($t.EndsWith($u)) { return [math]::Round([double]::Parse($t.Substring(0, $t.Length - $u.Length), [Globalization.CultureInfo]::InvariantCulture) * $units[$u], 1) }
    }
    return ""
}

$lines = New-Object System.Collections.Generic.List[string]
$lines.Add("time,container,cpu_pct,ram_mb")
[IO.File]::WriteAllLines($Out, $lines)
Write-Host "Writing $Out every $Every s$(if ($Minutes -gt 0) { " for $Minutes min" } else { ' - Ctrl+C to stop' })"
$end = if ($Minutes -gt 0) { (Get-Date).AddMinutes($Minutes) } else { [datetime]::MaxValue }

while ((Get-Date) -lt $end) {
    $now = Get-Date -Format "HH:mm:ss"
    $rows = docker stats --no-stream --format "{{.Name}}`t{{.CPUPerc}}`t{{.MemUsage}}" | Where-Object { $_ -like "*sitewatch*" }
    $new = New-Object System.Collections.Generic.List[string]
    foreach ($r in $rows) {
        $p = $r -split "`t"
        if ($p.Count -ne 3) { continue }
        $cpu = $p[1].Trim().TrimEnd("%")
        $ram = ConvertTo-MB (($p[2] -split "/")[0])
        $new.Add("$now,$($p[0]),$cpu,$ram")
        Write-Host ("  {0}  {1,-36} CPU {2,7} %   RAM {3,7} MB" -f $now, $p[0], $cpu, $ram)
    }
    if ($new.Count) { [IO.File]::AppendAllLines($Out, $new) }
    Start-Sleep -Seconds $Every
}
Write-Host "Done: $Out"
