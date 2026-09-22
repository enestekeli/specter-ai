param(
    [Parameter(Mandatory = $true)]
    [string]$Command,

    [string]$ProxyFile = "proxies.txt",

    [int]$Index = -1,

    [switch]$Random,

    [string]$ProxyDomains = "karararama.danistay.gov.tr,emsal.danistay.gov.tr"
)

$ErrorActionPreference = "Stop"

function Get-ProxyList {
    param([string]$Path)

    if (-not (Test-Path -LiteralPath $Path)) {
        throw "Proxy file not found: $Path"
    }

    $items = Get-Content -LiteralPath $Path |
        ForEach-Object { $_.Trim() } |
        Where-Object { $_ -and -not $_.StartsWith("#") }

    if (-not $items -or $items.Count -eq 0) {
        throw "Proxy file is empty: $Path"
    }

    return @($items)
}

$proxyList = Get-ProxyList -Path $ProxyFile

if ($Index -ge 0) {
    if ($Index -ge $proxyList.Count) {
        throw "Proxy index out of range. count=$($proxyList.Count) index=$Index"
    }
    $selectedProxy = $proxyList[$Index]
}
elseif ($Random) {
    $selectedProxy = Get-Random -InputObject $proxyList
}
else {
    $selectedProxy = $proxyList[0]
}

$env:SPECTER_PROXY_URL = $selectedProxy
$env:SPECTER_PROXY_DOMAINS = $ProxyDomains

Write-Host "[proxy] selected=$selectedProxy"
Write-Host "[proxy] domains=$ProxyDomains"
Write-Host "[proxy] command=$Command"

Invoke-Expression $Command
