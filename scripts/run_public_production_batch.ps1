param(
    [switch]$DryRun,
    [int]$Limit = 0,
    [int]$Parallel = 3,
    [int]$RetryFailed = 1,
    [double]$RetryBackoffSeconds = 3.0
)

$ErrorActionPreference = "Stop"

$productionSources = @(
    "kms",
    "aihm",
    "aym_norm",
    "aym_siyasi_parti",
    "aym_bireysel_emsal",
    "detsis",
    "rekabet",
    "kvkk",
    "mevzuatgov",
    "kik",
    "spk",
    "tihek",
    "ombudsman",
    "epdk",
    "bddk",
    "hsk",
    "masak",
    "rtuk",
    "uyusmazlik",
    "ysk",
    "sayistay",
    "sigorta_tahkim",
    "tbb_hakem_heyeti",
    "resmi_gazete",
    "tbmm_acik_veri",
    "istac",
    "tff_tahkim",
    "danistay"
)

$dryRunUnsupported = @(
    "aihm",
    "aym_norm",
    "aym_siyasi_parti",
    "detsis"
)

$limitUnsupported = @(
    "detsis"
)

$selectedSources = @($productionSources)
if ($DryRun) {
    $selectedSources = @($selectedSources | Where-Object { $_ -notin $dryRunUnsupported })
}
if ($Limit -gt 0) {
    $selectedSources = @($selectedSources | Where-Object { $_ -notin $limitUnsupported })
}

$command = @("python", "run_all.py", "--sources") + $selectedSources + @(
    "--parallel", "$Parallel",
    "--retry-failed", "$RetryFailed",
    "--retry-backoff-seconds", "$RetryBackoffSeconds"
)

if ($DryRun) {
    $command += "--dry-run"
}

if ($Limit -gt 0) {
    $command += @("--limit", "$Limit")
}

Write-Host "[batch] sources=$($selectedSources -join ',')"
Write-Host "[batch] parallel=$Parallel retry_failed=$RetryFailed dry_run=$DryRun limit=$Limit"
Write-Host "[batch] command=$($command -join ' ')"

& $command[0] $command[1..($command.Length - 1)]
