param(
    [int]$Workers = 12,
    [int]$RetryPasses = 2,
    [string]$PythonExe = "python",
    [switch]$ResetFirst,
    [switch]$SkipRetry,
    [switch]$ResumeFailedOnly,
    [int]$CooldownAfterChambers = 0,
    [int]$CooldownSeconds = 180,
    [switch]$RandomizeListPacing,
    [switch]$NightRunMode,
    [string]$StateDir = "data\raw\danistay_kararlari\batch_state"
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$statePath = Join-Path $RepoRoot $StateDir
New-Item -ItemType Directory -Force -Path $statePath | Out-Null

$failedPath = Join-Path $statePath "failed_chambers.txt"
$donePath = Join-Path $statePath "completed_chambers.txt"
$logPath = Join-Path $statePath "batch_run.log"

function Write-Log {
    param([string]$Message)
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    $line | Tee-Object -FilePath $logPath -Append
}

function Get-DanistayChambers {
    $code = @'
import json, requests
from sources.danistay.danistay_downloader import parse_search_page
session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0"})
chambers = parse_search_page(session)
print(json.dumps(chambers, ensure_ascii=False))
'@
    $json = $code | & $PythonExe -
    if (-not $json) {
        throw "Danistay chamber listesi alınamadı."
    }
    return ($json | ConvertFrom-Json)
}

function Get-RunQueue {
    if ($ResumeFailedOnly) {
        if (-not (Test-Path $failedPath)) {
            throw "ResumeFailedOnly istendi ama failed_chambers.txt bulunamadı."
        }
        $queue = Get-Content $failedPath | Where-Object { $_.Trim() } | Sort-Object -Unique
        if (-not $queue) {
            throw "ResumeFailedOnly için failed queue boş."
        }
        return $queue
    }

    return Get-DanistayChambers
}

function Invoke-ChamberRun {
    param(
        [string]$Chamber,
        [switch]$Reset
    )

    Write-Log ("START chamber={0}" -f $Chamber)
    $args = @(
        "sources/danistay/danistay_downloader.py",
        "--chamber", $Chamber,
        "--workers", "$Workers"
    )
    if ($Reset) {
        $args += "--reset"
    }

    & $PythonExe @args
    $exitCode = $LASTEXITCODE

    if ($exitCode -eq 0) {
        Add-Content -Path $donePath -Value $Chamber
        Write-Log ("DONE chamber={0}" -f $Chamber)
        return $true
    }

    Add-Content -Path $failedPath -Value $Chamber
    Write-Log ("FAIL chamber={0} exit={1}" -f $Chamber, $exitCode)
    return $false
}

if (Test-Path $failedPath) { Remove-Item -LiteralPath $failedPath -Force }
if ((-not $ResumeFailedOnly) -and (Test-Path $donePath)) { Remove-Item -LiteralPath $donePath -Force }

if ($NightRunMode) {
    $Workers = [Math]::Min($Workers, 8)
    if (-not $env:DANISTAY_LIST_MIN_INTERVAL) { $env:DANISTAY_LIST_MIN_INTERVAL = "2.0" }
    if (-not $env:DANISTAY_LIST_RETRY_BASE) { $env:DANISTAY_LIST_RETRY_BASE = "3" }
    if (-not $env:DANISTAY_LIST_RETRY_MAX) { $env:DANISTAY_LIST_RETRY_MAX = "60" }
    if (-not $env:DANISTAY_LIST_MAX_RETRIES) { $env:DANISTAY_LIST_MAX_RETRIES = "12" }
    if (-not $env:DANISTAY_LIST_JITTER_MAX) { $env:DANISTAY_LIST_JITTER_MAX = "0.75" }
}

$env:DANISTAY_LIST_MIN_INTERVAL = if ($env:DANISTAY_LIST_MIN_INTERVAL) { $env:DANISTAY_LIST_MIN_INTERVAL } else { "0.8" }
$env:DANISTAY_LIST_RETRY_BASE = if ($env:DANISTAY_LIST_RETRY_BASE) { $env:DANISTAY_LIST_RETRY_BASE } else { "2" }
$env:DANISTAY_LIST_RETRY_MAX = if ($env:DANISTAY_LIST_RETRY_MAX) { $env:DANISTAY_LIST_RETRY_MAX } else { "30" }
$env:DANISTAY_LIST_MAX_RETRIES = if ($env:DANISTAY_LIST_MAX_RETRIES) { $env:DANISTAY_LIST_MAX_RETRIES } else { "8" }
$env:DANISTAY_PAGE_SIZE = if ($env:DANISTAY_PAGE_SIZE) { $env:DANISTAY_PAGE_SIZE } else { "100" }
$env:DANISTAY_LIST_JITTER_MAX = if ($env:DANISTAY_LIST_JITTER_MAX) { $env:DANISTAY_LIST_JITTER_MAX } else { "0" }

if ($RandomizeListPacing -and [double]$env:DANISTAY_LIST_JITTER_MAX -le 0) {
    $env:DANISTAY_LIST_JITTER_MAX = "0.5"
}

$chambers = Get-RunQueue
Write-Log ("CHAMBERS total={0} workers={1} resume_failed_only={2} night_run={3} jitter={4}" -f $chambers.Count, $Workers, $ResumeFailedOnly.IsPresent, $NightRunMode.IsPresent, $env:DANISTAY_LIST_JITTER_MAX)

$first = $true
$processedSinceCooldown = 0
foreach ($chamber in $chambers) {
    Invoke-ChamberRun -Chamber $chamber -Reset:($ResetFirst -and $first) | Out-Null
    $first = $false
    $processedSinceCooldown += 1

    if ($CooldownAfterChambers -gt 0 -and $processedSinceCooldown -ge $CooldownAfterChambers) {
        Write-Log ("COOLDOWN chambers={0} seconds={1}" -f $processedSinceCooldown, $CooldownSeconds)
        Start-Sleep -Seconds $CooldownSeconds
        $processedSinceCooldown = 0
    }
}

if ($SkipRetry) {
    Write-Log "SKIP retry passes"
    exit 0
}

for ($pass = 1; $pass -le $RetryPasses; $pass++) {
    if (-not (Test-Path $failedPath)) {
        Write-Log ("RETRY pass={0} no failed chambers" -f $pass)
        break
    }

    $failed = Get-Content $failedPath | Where-Object { $_.Trim() } | Sort-Object -Unique
    if (-not $failed) {
        Write-Log ("RETRY pass={0} empty queue" -f $pass)
        break
    }

    Write-Log ("RETRY pass={0} chambers={1}" -f $pass, $failed.Count)
    Remove-Item -LiteralPath $failedPath -Force

    foreach ($chamber in $failed) {
        Invoke-ChamberRun -Chamber $chamber | Out-Null
    }
}

Write-Log "BATCH finished"
