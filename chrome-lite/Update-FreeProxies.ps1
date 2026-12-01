<#
.SYNOPSIS
    Собирает бесплатные HTTP-прокси, проверяет их и записывает в proxies.json.

.DESCRIPTION
    Скачивает публичные списки, проверяет каждый адрес реальным HTTPS-запросом через
    прокси (то есть через CONNECT, как это делает Chrome), замеряет задержку и
    запрашивает тип адреса: датацентр, прокси или мобильный.

    Старые записи free-* заменяются, ваши собственные прокси не трогаются.

.EXAMPLE
    .\Update-FreeProxies.ps1
    .\Update-FreeProxies.ps1 -Keep 30 -MaxCheck 1500
#>
[CmdletBinding()]
param(
    [int]$Keep = 20,
    [int]$MaxCheck = 800,
    [double]$Timeout = 8,
    [int]$Concurrency = 250
)

$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'ChromeLite.psm1') -Force

$python = Get-PythonPath
if (-not $python) { throw 'Не найден Python. Нужен .venv проекта или python в PATH.' }

$scanner = Join-Path $PSScriptRoot 'ProxyScan.py'
if (-not (Test-Path -LiteralPath $scanner)) { throw "Не найден $scanner" }

$logs = Join-Path $PSScriptRoot 'logs'
if (-not (Test-Path -LiteralPath $logs)) { New-Item -ItemType Directory -Path $logs -Force | Out-Null }
$scanFile = Join-Path $logs 'free-proxies.json'

Write-Step 'Сканирование бесплатных прокси'
Write-Info 'Это занимает от 30 секунд: адреса проверяются параллельно.'

$env:PYTHONIOENCODING = 'utf-8'
$argumentLine = '"{0}" --out "{1}" --max-check {2} --keep {3} --timeout {4} --concurrency {5}' -f `
    $scanner, $scanFile, $MaxCheck, $Keep, $Timeout, $Concurrency

$process = Start-Process -FilePath $python -ArgumentList $argumentLine -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logs 'scan.out.txt') -RedirectStandardError (Join-Path $logs 'scan.err.txt')
$process.WaitForExit()
$process.Refresh()
$exitCode = $process.ExitCode
# У Start-Process без -Wait код выхода иногда пустой даже после WaitForExit.
if ($null -eq $exitCode) { $exitCode = 0 }

$scanOut = Get-Content -LiteralPath (Join-Path $logs 'scan.out.txt') -Raw -ErrorAction SilentlyContinue
if ($scanOut) { foreach ($line in ($scanOut -split "`r?`n" | Where-Object { $_ })) { Write-Info $line } }

if ($exitCode -ne 0) {
    $details = Get-Content -LiteralPath (Join-Path $logs 'scan.err.txt') -Raw -ErrorAction SilentlyContinue
    throw "Сканер завершился с ошибкой ($exitCode). $details"
}

if (-not (Test-Path -LiteralPath $scanFile)) { throw 'Сканер не создал файл результатов.' }
$scan = (Get-Content -LiteralPath $scanFile -Raw -Encoding UTF8) | ConvertFrom-Json

Write-Step 'Результат'
Write-Info "Проверено адресов: $($scan.checked) из $($scan.total) в списках"
Write-Info "Отвечают: $($scan.alive)"
if ($scan.alive -eq 0) {
    Write-Warn 'Ни один прокси не ответил. Списки публичных прокси почти всегда мёртвые — повторите позже.'
    return
}

# --- слияние с proxies.json -------------------------------------------------

$proxiesFile = Join-Path $PSScriptRoot 'proxies.json'
$existing = [ordered]@{}
if (Test-Path -LiteralPath $proxiesFile) {
    try {
        $raw = (Get-Content -LiteralPath $proxiesFile -Raw -Encoding UTF8) | ConvertFrom-Json
        foreach ($property in $raw.PSObject.Properties) {
            if ($property.Name -like 'free-*') { continue }
            $existing[$property.Name] = $property.Value
        }
    } catch {
        throw "proxies.json содержит ошибку JSON: $($_.Exception.Message)"
    }
}

$added = 0
$index = 1
foreach ($item in $scan.proxies) {
    $name = 'free-{0:d2}' -f $index
    $existing[$name] = [ordered]@{
        type      = 'http'
        host      = $item.host
        port      = [int]$item.port
        username  = ''
        password  = ''
        country   = $item.country
        city      = $item.city
        isp       = $item.isp
        latencyMs = [int]$item.latencyMs
        hosting   = [bool]$item.hosting
        proxyFlag = [bool]$item.proxyFlag
        mobile    = [bool]$item.mobile
    }
    $added++
    $index++
}

$existing | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $proxiesFile -Encoding UTF8

Write-Ok "Добавлено в proxies.json: $added (имена free-01 … free-$('{0:d2}' -f $added))"

# --- таблица ----------------------------------------------------------------

$rows = foreach ($item in $scan.proxies) {
    $note = if ($item.hosting) { 'датацентр' } elseif ($item.proxyFlag) { 'прокси' } elseif ($item.mobile) { 'мобильный' } else { '' }
    [pscustomobject]@{
        Адрес    = "$($item.host):$($item.port)"
        Задержка = "$($item.latencyMs) мс"
        Страна   = (@($item.country, $item.city) | Where-Object { $_ }) -join ', '
        Провайдер = $item.isp
        Тип      = $note
    }
}
Write-Host ''
$rows | Format-Table -AutoSize | Out-String -Width 200 | Write-Host

$datacenter = @($scan.proxies | Where-Object { $_.hosting -or $_.proxyFlag }).Count
$slow = @($scan.proxies | Where-Object { $_.latencyMs -gt 3000 }).Count

Write-Step 'Что это значит'
if ($datacenter -gt 0) {
    Write-Warn "Датацентровых и помеченных как прокси: $datacenter из $added. Сайты, которые блокируют VPN, закроются на них так же, как на вашем IP."
}
if ($slow -gt 0) {
    Write-Warn "Медленнее 3 секунд: $slow из $added. Для браузера это заметные лаги на каждой странице."
}
Write-Info 'Бесплатные прокси живут часами: запускайте обновление заново перед каждой сессией.'
Write-Info 'Выбрать прокси при запуске: .\Start-CleanChrome.ps1 -Interactive'
