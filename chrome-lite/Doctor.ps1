<#
.SYNOPSIS
    Диагностика сети и браузера: какой у вас IP, работает ли прокси, и чем именно вас блокирует сайт.

.DESCRIPTION
    Проверяет Chrome, системный прокси, VPN-адаптеры, DNS, внешний IPv4/IPv6,
    каждый прокси из proxies.json (через реальный путь Chrome — локальный посредник)
    и, если указан -Url, сравнивает ответ сайта напрямую и через каждый прокси.
    В конце выдаёт вердикт: блок по IP, блок по кукам/аккаунту, или блоков нет.

.EXAMPLE
    .\Doctor.ps1
    .\Doctor.ps1 -Url https://example.com
#>
[CmdletBinding()]
param(
    [string]$Url = '',
    [switch]$SkipProxies,
    [switch]$NoReport
)

$ErrorActionPreference = 'Continue'
Import-Module (Join-Path $PSScriptRoot 'ChromeLite.psm1') -Force

$reportDir = Join-Path $PSScriptRoot 'logs'
$checks = New-Object System.Collections.Generic.List[object]
$started = Get-Date

$script:sectionNo = 0
function Next-Section {
    param([string]$Title)
    $script:sectionNo++
    Write-Step "$script:sectionNo. $Title"
}

function Add-Check {
    param([string]$Name, [string]$Status, [string]$Detail)
    $checks.Add([pscustomobject]@{ Name = $Name; Status = $Status; Detail = $Detail })
    switch ($Status) {
        'ok'   { Write-Ok $Detail }
        'warn' { Write-Warn $Detail }
        'fail' { Write-Fail $Detail }
        default { Write-Info $Detail }
    }
}

Write-Host ''
Write-Host '  chrome-lite: диагностика' -ForegroundColor White
Write-Host "  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -ForegroundColor DarkGray

# --- 1. Chrome -------------------------------------------------------------
Next-Section 'Браузер'

$chrome = Get-ChromePath
$chromeVersion = Get-ChromeVersion $chrome

if ($chrome) {
    Add-Check 'chrome' 'ok' "Chrome $chromeVersion — $chrome"
    if ($chromeVersion) {
        $major = ($chromeVersion -split '\.')[0]
        Set-UserAgent "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/$major.0.0.0 Safari/537.36"
    }
} else {
    Add-Check 'chrome' 'fail' 'Google Chrome не найден.'
}

$browserProcesses = @(Get-CimInstance Win32_Process -Filter "Name = 'chrome.exe'" -ErrorAction SilentlyContinue)
$profilesSeen = New-Object System.Collections.Generic.List[string]
foreach ($process in $browserProcesses) {
    if ($process.CommandLine -match '--user-data-dir=(?:"([^"]+)"|(\S+))') {
        $value = if ($matches[1]) { $matches[1] } else { $matches[2] }
        if (-not $profilesSeen.Contains($value)) { $profilesSeen.Add($value) }
    }
}
if ($profilesSeen.Count -gt 0) {
    Add-Check 'chrome-profiles' 'info' "Открыто отдельных профилей: $($profilesSeen.Count)"
    foreach ($value in $profilesSeen) { Write-Info $value }
} else {
    Add-Check 'chrome-profiles' 'info' 'Отдельные профили с --user-data-dir сейчас не запущены.'
}

$cleanProfiles = Join-Path $PSScriptRoot '.profiles'
if (Test-Path -LiteralPath $cleanProfiles) {
    $names = Get-ChildItem -LiteralPath $cleanProfiles -Directory | Select-Object -ExpandProperty Name
    if ($names) { Add-Check 'chrome-lite-profiles' 'info' "Профили chrome-lite: $($names -join ', ')" }
}

# --- 2. Системная сеть -----------------------------------------------------
Next-Section 'Системная сеть'

$gateways = @(Get-NetIPConfiguration -ErrorAction SilentlyContinue | Where-Object { $_.IPv4DefaultGateway -or $_.IPv6DefaultGateway })
foreach ($gateway in $gateways) {
    $address = $gateway.IPv4Address.IPAddress
    Write-Info "$($gateway.InterfaceAlias): $address"
}
if ($gateways.Count -eq 0) { Add-Check 'adapters' 'warn' 'Нет активных сетевых интерфейсов с шлюзом.' }
else { Add-Check 'adapters' 'ok' "Активных интерфейсов: $($gateways.Count)" }

$vpnAdapters = @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object {
    $_.InterfaceDescription -match 'VPN|TAP-|WireGuard|OpenVPN|Wintun|Tailscale|ZeroTier|Proton|NordLynx' -and $_.Status -eq 'Up'
})
if ($vpnAdapters.Count -gt 0) {
    Add-Check 'vpn' 'warn' "Активен VPN-адаптер: $(($vpnAdapters | Select-Object -ExpandProperty Name) -join ', ')"
} else {
    Add-Check 'vpn' 'info' 'Активных VPN-адаптеров не найдено.'
}

$internetSettings = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' -ErrorAction SilentlyContinue
$systemProxyOn = $internetSettings.ProxyEnable -eq 1
$pacUrl = $internetSettings.AutoConfigURL
if ($systemProxyOn) {
    Add-Check 'system-proxy' 'warn' "В Windows включён системный прокси: $($internetSettings.ProxyServer)"
} elseif ($pacUrl) {
    Add-Check 'system-proxy' 'warn' "В Windows включён PAC: $pacUrl"
} else {
    Add-Check 'system-proxy' 'ok' 'Системный прокси в Windows выключен.'
}

$envProxy = @($env:HTTP_PROXY, $env:HTTPS_PROXY, $env:ALL_PROXY) | Where-Object { $_ }
if ($envProxy) {
    Add-Check 'env-proxy' 'warn' "Переменные окружения прокси: $($envProxy -join ', ')"
} else {
    Add-Check 'env-proxy' 'ok' 'Переменные окружения прокси не заданы.'
}

$dnsServers = @(Get-DnsClientServerAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.ServerAddresses } | ForEach-Object { $_.ServerAddresses } | Select-Object -Unique)
if ($dnsServers) {
    Add-Check 'dns' 'info' "DNS-серверы: $($dnsServers -join ', ')"
    Add-Check 'dns-doh' 'info' 'Проверьте в chrome://settings/security, включён ли «Защищённый DNS».'
}

try {
    $dohEnabled = (Get-ItemProperty 'HKLM:\SOFTWARE\Policies\Google\Chrome' -ErrorAction Stop).DnsOverHttpsMode
    if ($dohEnabled) { Add-Check 'dns-doh-policy' 'warn' "DoH задан политикой Chrome: $dohEnabled" }
} catch { }

# --- 3. Внешний IP ---------------------------------------------------------
Next-Section 'Ваш внешний адрес (напрямую)'

$direct = Get-PublicIpInfo
if ($direct.Ip) {
    Add-Check 'ip-direct' 'ok' "IPv4: $($direct.Ip)"
    if ($direct.Country -or $direct.Isp) {
        Write-Info "$($direct.Country) $($direct.City) — $($direct.Isp)"
    }
    if ($direct.Asn) { Write-Info $direct.Asn }
    Write-Info "Источник: $($direct.Source)"

    $directKind = 'обычный провайдер'
    if ($direct.Mobile) { $directKind = 'мобильный оператор' }
    elseif ($direct.Hosting) { $directKind = 'датацентр' }
    elseif ($direct.ProxyFlag) { $directKind = 'помечен как прокси или VPN' }
    Add-Check 'ip-kind' 'info' "Тип адреса: $directKind"
    if ($direct.Hosting -or $direct.ProxyFlag) {
        Add-Check 'ip-kind-block' 'warn' 'Сайты, которые блокируют VPN, закроются и на этом адресе.'
    }
} else {
    Add-Check 'ip-direct' 'fail' "Не удалось определить внешний IP. $($direct.Error)"
}

$ipv6 = Get-Ipv6Info
switch ($ipv6.Status) {
    'present' {
        Add-Check 'ipv6' 'warn' "Есть IPv6: $($ipv6.Ip) — сайт может видеть его вместо IPv4 и обходить IPv4-блокировки."
    }
    'absent' {
        Add-Check 'ipv6' 'ok' 'Внешнего IPv6 нет, только IPv4.'
    }
    default {
        Add-Check 'ipv6' 'warn' "Проверить IPv6 не удалось: $($ipv6.Error)"
    }
}

# --- 4. Прокси -------------------------------------------------------------
$proxyResults = @()

if (-not $SkipProxies) {
    Next-Section 'Прокси из proxies.json'

    $table = Get-ProxyTable
    $configured = @()
    foreach ($name in ($table.Keys | Sort-Object)) {
        $entry = $table[$name]
        if ($null -eq $entry) { continue }
        if (-not $entry.host -or [int]$entry.port -le 0) {
            Add-Check "proxy-$name" 'info' "$name пропущен: не заполнены host и port."
            continue
        }
        $configured += $name
    }

    if ($configured.Count -eq 0) {
        Add-Check 'proxies' 'info' 'В proxies.json нет ни одного заполненного прокси — проверять нечего.'
    }

    foreach ($name in $configured) {
        $relay = $null
        try {
            $spec = Resolve-ProxySpec $name
            $relay = Start-ProxyRelay $spec
            $watch = [Diagnostics.Stopwatch]::StartNew()
            $info = Get-PublicIpInfo -ProxyUri $relay.Uri
            $watch.Stop()

            if (-not $info.Ip) {
                $proxyResults += [pscustomobject]@{ Name = $name; Ip = $null; Ok = $false; LatencyMs = $watch.ElapsedMilliseconds }
                Add-Check "proxy-$name" 'fail' "$name ($(Get-ProxyLabel $spec)) — нет ответа. $($info.Error)"
                continue
            }

            $same = ($info.Ip -eq $direct.Ip)
            $proxyResults += [pscustomobject]@{ Name = $name; Ip = $info.Ip; Ok = $true; LatencyMs = $watch.ElapsedMilliseconds; SameAsDirect = $same }

            if ($same) {
                Add-Check "proxy-$name" 'warn' "$name -> $($info.Ip) (совпадает с прямым IP: прокси не меняет адрес или прозрачный). $($watch.ElapsedMilliseconds) мс"
            } else {
                $geo = @($info.Country, $info.City, $info.Isp) | Where-Object { $_ }
                $kind = ''
                if ($info.Hosting) { $kind = ', датацентр — сайты с блокировкой VPN его не пустят' }
                elseif ($info.ProxyFlag) { $kind = ', помечен как прокси' }
                elseif ($info.Mobile) { $kind = ', мобильный' }
                $level = if ($kind) { 'warn' } else { 'ok' }
                Add-Check "proxy-$name" $level "$name -> $($info.Ip) ($($geo -join ', ')). $($watch.ElapsedMilliseconds) мс$kind"
            }
        } catch {
            $proxyResults += [pscustomobject]@{ Name = $name; Ip = $null; Ok = $false }
            Add-Check "proxy-$name" 'fail' "$name — $($_.Exception.Message)"
        } finally {
            Stop-ProxyRelay $relay
        }
    }
}

# --- 5. Целевой сайт -------------------------------------------------------
$urlStatus = @()

if ($Url) {
    Next-Section "Проверка адреса"
    Write-Info $Url

    $directStatus = Get-HttpStatus -Uri $Url
    $urlStatus += [pscustomobject]@{ Route = 'direct'; Status = $directStatus.Status; Error = $directStatus.Error }
    if ($directStatus.Status) {
        $label = "direct -> HTTP $($directStatus.Status)"
        Add-Check 'url-direct' 'ok' $label
    } else {
        Add-Check 'url-direct' 'fail' "direct -> нет ответа: $($directStatus.Error)"
    }

    foreach ($result in $proxyResults) {
        if (-not $result.Ok) { continue }
        $relay = $null
        try {
            $spec = Resolve-ProxySpec $result.Name
            $relay = Start-ProxyRelay $spec
            $status = Get-HttpStatus -Uri $Url -ProxyUri $relay.Uri
            $urlStatus += [pscustomobject]@{ Route = $result.Name; Status = $status.Status; Error = $status.Error }
            if ($status.Status) {
                Add-Check "url-$($result.Name)" 'ok' "$($result.Name) -> HTTP $($status.Status)"
            } else {
                Add-Check "url-$($result.Name)" 'fail' "$($result.Name) -> нет ответа: $($status.Error)"
            }
        } catch {
            Add-Check "url-$($result.Name)" 'fail' "$($result.Name) -> $($_.Exception.Message)"
        } finally {
            Stop-ProxyRelay $relay
        }
    }
}

# --- 6. Вердикт ------------------------------------------------------------
Next-Section 'Вердикт'

$blockCodes = @(403, 429, 451, 503)
$directBlocked = $false
$directOk = $false
$proxyBlocked = @()
$proxyOk = @()

if ($Url) {
    $directEntry = $urlStatus | Where-Object { $_.Route -eq 'direct' } | Select-Object -First 1
    if ($directEntry -and $directEntry.Status) {
        $directBlocked = $blockCodes -contains [int]$directEntry.Status
        $directOk = -not $directBlocked
    }
    foreach ($entry in $urlStatus) {
        if ($entry.Route -eq 'direct' -or -not $entry.Status) { continue }
        if ($blockCodes -contains [int]$entry.Status) { $proxyBlocked += $entry.Route }
        else { $proxyOk += $entry.Route }
    }
}

$lines = New-Object System.Collections.Generic.List[string]

if (-not $Url) {
    $lines.Add('Адрес сайта не указан.')
    $lines.Add('Запустите: .\Doctor.ps1 -Url https://ваш-сайт — тогда появится вердикт по типу блокировки.')
} elseif (-not $directEntry -or -not $directEntry.Status) {
    $lines.Add('Сайт не ответил напрямую: это не бан, а проблема связи (DNS, TLS, файрвол).')
} elseif ($directOk) {
    $lines.Add("С этого IP сайт открывается (HTTP $($directEntry.Status)).")
    $lines.Add('Значит ваша блокировка не по IP, а по cookie, аккаунту или отпечатку браузера.')
    $lines.Add('Решение: отдельный чистый профиль — .\Start-CleanChrome.ps1 -Fresh')
} elseif ($directBlocked -and $proxyOk.Count -gt 0) {
    $lines.Add("Напрямую сайт отдаёт HTTP $($directEntry.Status), а через прокси ($($proxyOk -join ', ')) — работает.")
    $lines.Add('Это блок по IP. Ваш адрес нужно менять: прокси, VPN или мобильный интернет.')
    $lines.Add("Запуск: .\Start-CleanChrome.ps1 -Proxy $($proxyOk[0]) -Fresh")
} elseif ($directBlocked -and $proxyBlocked.Count -gt 0 -and $proxyOk.Count -eq 0) {
    $lines.Add("Блокировка держится и напрямую, и через прокси (HTTP $($directEntry.Status)).")
    $lines.Add('Это не IP: блок по аккаунту, cookie или отпечатку браузера.')
    $lines.Add('Решение: .\Start-CleanChrome.ps1 -Fresh, и не входите в тот же аккаунт.')
} elseif ($directBlocked) {
    $lines.Add("Напрямую сайт отдаёт HTTP $($directEntry.Status); рабочих прокси для сравнения нет.")
    $lines.Add('Настройте proxies.json и повторите проверку, чтобы отделить блок по IP от блокировки по аккаунту.')
} else {
    $lines.Add("Ответ сайта: HTTP $($directEntry.Status).")
}

if ($ipv6.Status -eq 'present') {
    $lines.Add('Внимание: есть внешний IPv6 — он может уходить мимо прокси и выдавать реальный адрес.')
}

foreach ($line in $lines) { Write-Host ''; Write-Host "  $line" -ForegroundColor White }

# --- 7. Отчёт --------------------------------------------------------------
if (-not $NoReport) {
    try {
        if (-not (Test-Path -LiteralPath $reportDir)) { New-Item -ItemType Directory -Path $reportDir -Force | Out-Null }
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $reportPath = Join-Path $reportDir "doctor-$stamp.json"
        $payload = [pscustomobject]@{
            directKind  = $directKind
            generatedAt = (Get-Date).ToString('o')
            elapsedSec  = [math]::Round(((Get-Date) - $started).TotalSeconds, 1)
            chrome      = [pscustomobject]@{ path = $chrome; version = $chromeVersion }
            directIp    = $direct
            ipv6        = $ipv6
            proxies     = $proxyResults
            url         = $Url
            urlStatus   = $urlStatus
            verdict     = ($lines -join ' ')
            checks      = $checks
        }
        $payload | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $reportPath -Encoding UTF8
        Write-Host ''
        Write-Host "  Отчёт: $reportPath" -ForegroundColor DarkGray
    } catch {
        Write-Warn "Не удалось сохранить отчёт: $($_.Exception.Message)"
    }
}

Write-Host ''
