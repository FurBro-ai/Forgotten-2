<#
.SYNOPSIS
    Chrome с отдельным чистым профилем и своим прокси на каждый профиль.

.DESCRIPTION
    Профиль хранится в .profiles\<имя> и не пересекается с вашим основным Chrome.
    Прокси берётся так: -Proxy, иначе привязка из profiles.json, иначе direct.
    -Interactive спрашивает профиль и прокси при запуске, -All открывает все
    профили из profiles.json, каждому со своим прокси.

.EXAMPLE
    .\Start-CleanChrome.ps1
    .\Start-CleanChrome.ps1 -Interactive
    .\Start-CleanChrome.ps1 -All
    .\Start-CleanChrome.ps1 -Profile browser-1 -Proxy free-03 -Fresh
#>
[CmdletBinding()]
param(
    [string]$Profile,
    [string]$Proxy,
    [string]$Url = '',
    [switch]$Incognito,
    [switch]$Fresh,
    [switch]$Wipe,
    [switch]$Strict,
    [switch]$DryRun,
    [switch]$ListProxies,
    [switch]$Interactive,
    [switch]$All
)

$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'ChromeLite.psm1') -Force

$chrome = Get-ChromePath
$profilesRoot = Join-Path $PSScriptRoot '.profiles'
$profilesFile = Join-Path $PSScriptRoot 'profiles.json'
$profilesRootFull = [IO.Path]::GetFullPath($profilesRoot).TrimEnd('\') + '\'

# --- привязки профилей ------------------------------------------------------

function Get-ProfileBindings {
    if (-not (Test-Path -LiteralPath $profilesFile)) { return [ordered]@{} }
    try {
        $raw = (Get-Content -LiteralPath $profilesFile -Raw -Encoding UTF8) | ConvertFrom-Json
    } catch {
        throw "profiles.json содержит ошибку JSON: $($_.Exception.Message)"
    }
    $bindings = [ordered]@{}
    foreach ($property in $raw.PSObject.Properties) {
        $value = $property.Value
        $proxyName = 'direct'
        $fresh = $false
        if ($value -is [string]) {
            $proxyName = $value
        } elseif ($null -ne $value) {
            if ($value.proxy) { $proxyName = [string]$value.proxy }
            if ($value.fresh) { $fresh = [bool]$value.fresh }
        }
        $bindings[$property.Name] = [pscustomobject]@{ Proxy = $proxyName; Fresh = $fresh }
    }
    return $bindings
}

function Get-EffectiveProxyName {
    param([string]$ProfileName, [string]$Explicit, $Bindings)
    if ($Explicit) { return $Explicit }
    if ($Bindings.Contains($ProfileName) -and $Bindings[$ProfileName].Proxy) {
        return $Bindings[$ProfileName].Proxy
    }
    return 'direct'
}

# --- меню -------------------------------------------------------------------

function Format-ProxyMenu {
    param($Table)
    $rows = @()
    $index = 1
    foreach ($name in ($Table.Keys | Sort-Object)) {
        $entry = $Table[$name]
        if ($null -eq $entry) {
            $rows += [pscustomobject]@{ N = $index; Name = $name; Type = 'direct'; Address = '—'; Where = ''; Ping = ''; Note = '' }
        } else {
            $address = if ($entry.host) { "$($entry.host):$($entry.port)" } else { 'не настроен' }
            $where = @($entry.country, $entry.city) | Where-Object { $_ }
            $ping = if ($entry.latencyMs) { "$($entry.latencyMs) мс" } else { '' }
            $note = ''
            if ($entry.hosting) { $note = 'датацентр — такой IP сайты банят' }
            elseif ($entry.proxyFlag) { $note = 'помечен как прокси' }
            elseif ($entry.mobile) { $note = 'мобильный' }
            $rows += [pscustomobject]@{ N = $index; Name = $name; Type = $entry.type; Address = $address; Where = ($where -join ', '); Ping = $ping; Note = $note }
        }
        $index++
    }
    return $rows
}

function Show-ProxyMenu {
    param($Table)
    $rows = Format-ProxyMenu $Table
    Write-Host ''
    Write-Host '  Прокси:' -ForegroundColor White
    foreach ($row in $rows) {
        $line = '   {0,2}) {1,-14} {2,-7} {3,-22} {4,-22} {5,-8} {6}' -f $row.N, $row.Name, $row.Type, $row.Address, $row.Where, $row.Ping, $row.Note
        $color = if ($row.Note) { 'Yellow' } else { 'Gray' }
        Write-Host $line -ForegroundColor $color
    }
    return $rows
}

# --- одна сессия ------------------------------------------------------------

function Test-ProfileInUse {
    param([string]$Directory)
    $needle = [IO.Path]::GetFullPath($Directory).TrimEnd('\')
    $processes = Get-CimInstance Win32_Process -Filter "Name = 'chrome.exe'" -ErrorAction SilentlyContinue
    foreach ($process in $processes) {
        $commandLine = $process.CommandLine
        if ($commandLine -and $commandLine.Contains('--user-data-dir=') -and
            $commandLine.IndexOf($needle, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
            return $true
        }
    }
    return $false
}

function Clear-ProfileStorage {
    param([string]$Directory)
    $defaultDir = Join-Path $Directory 'Default'
    $targets = @(
        'Network\Cookies', 'Network\Cookies-journal', 'Network\Network Persistent State',
        'Local Storage', 'Session Storage', 'IndexedDB', 'Service Worker', 'Cache', 'Code Cache',
        'GPUCache', 'DawnGraphiteCache', 'DawnWebGPUCache', 'Sessions', 'History', 'History-journal',
        'Visited Links', 'Web Data', 'Web Data-journal', 'TransportSecurity', 'Shortcuts', 'Top Sites'
    )
    $removed = 0
    foreach ($target in $targets) {
        $path = Join-Path $defaultDir $target
        if (Test-Path -LiteralPath $path) {
            Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue
            $removed++
        }
    }
    return $removed
}

function Start-ChromeSession {
    param(
        [string]$ProfileName,
        [string]$ProxyName,
        [string]$TargetUrl,
        [bool]$WipeProfile,
        [bool]$FreshProfile,
        [bool]$UseIncognito,
        [bool]$StrictProxy,
        [bool]$Dry
    )

    if ($ProfileName -notmatch '^[A-Za-z0-9._-]{1,32}$') {
        throw "Имя профиля '$ProfileName' недопустимо: только латиница, цифры, точка, дефис и подчёркивание, до 32 символов."
    }

    $profileDir = Join-Path $profilesRoot $ProfileName
    $profileDirFull = [IO.Path]::GetFullPath($profileDir)
    if (-not $profileDirFull.StartsWith($profilesRootFull, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Путь профиля вышел за пределы $profilesRootFull — запуск отменён."
    }

    Write-Step "Профиль: $ProfileName"

    if (Test-ProfileInUse $profileDir) {
        throw "Профиль '$ProfileName' уже открыт в Chrome. Закройте его окно и запустите заново."
    }

    if ($WipeProfile -and (Test-Path -LiteralPath $profileDir)) {
        Remove-Item -LiteralPath $profileDir -Recurse -Force
        Write-Ok 'Профиль удалён целиком.'
    }

    if (-not (Test-Path -LiteralPath $profileDir)) {
        New-Item -ItemType Directory -Path $profileDir -Force | Out-Null
        Write-Ok 'Создан новый профиль.'
    }

    if ($FreshProfile) {
        $count = Clear-ProfileStorage -Directory $profileDir
        if ($count -gt 0) { Write-Ok "Очищено элементов состояния: $count (cookie, хранилище, кэш, история)." }
        else { Write-Info 'Очищать было нечего — профиль уже чистый.' }
    }

    Write-Step 'Прокси'
    $spec = Resolve-ProxySpec $ProxyName
    $relay = $null
    $proxyArgs = @()

    if ($null -eq $spec) {
        Write-Ok 'direct: Chrome пойдёт напрямую, ваш обычный IP.'
    } else {
        if (-not (Test-ProxySpecComplete $spec)) {
            throw "Прокси '$ProxyName' не настроен: впишите host и port в proxies.json."
        }
        Write-Ok (Get-ProxyLabel $spec)
        if ($spec.Hosting) {
            Write-Warn 'Это датацентр: сайты, которые блокируют VPN, закроются снова.'
        }

        if ($spec.Username) {
            if ($Dry) {
                Write-Info 'Есть авторизация: при реальном запуске поднимется локальный посредник.'
                $proxyArgs = @('--proxy-server=http://127.0.0.1:<порт посредника>')
            } else {
                $relay = Start-ProxyRelay $spec
                Write-Ok "Локальный посредник: $($relay.Uri) (логин и пароль добавит он)"
                $proxyArgs = @("--proxy-server=$($relay.Uri)")
            }
        } else {
            $proxyArgs = @("--proxy-server=$($spec.Type)://$($spec.Host):$($spec.Port)")
        }

        $proxyArgs += '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'
        $proxyArgs += '--disable-quic'
        $proxyArgs += '--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1'
        if ($StrictProxy) { $proxyArgs += '--proxy-bypass-list=<-loopback>' }
    }

    $arguments = @(
        "--user-data-dir=$profileDir"
        '--no-first-run'
        '--no-default-browser-check'
        '--disable-features=ChromeSignin,AutofillServerCommunication'
        '--new-window'
    )
    $arguments += $proxyArgs
    if ($UseIncognito) { $arguments += '--incognito' }
    if ($TargetUrl) { $arguments += $TargetUrl }

    # Start-Process в Windows PowerShell 5.1 не экранирует пробелы, а путь к профилю и правило
    # DNS-резолвера их содержат. Собираем строку с явными кавычками: Chrome разбирает её
    # через CommandLineToArgvW и понимает такой формат.
    $argumentLine = ($arguments | ForEach-Object {
        if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
    }) -join ' '

    Write-Step 'Запуск'
    Write-Info "Chrome: $(Get-ChromeVersion $chrome)"
    Write-Info "Каталог профиля: $profileDir"
    if ($UseIncognito) { Write-Info 'Включён режим инкогнито поверх чистого профиля.' }

    if ($Dry) {
        Write-Step 'Команда (dry run)'
        Write-Info ('"' + $chrome + '" ' + $argumentLine)
        return $null
    }

    try {
        $chromeProcess = Start-Process -FilePath $chrome -ArgumentList $argumentLine -PassThru
    } catch {
        if ($relay) { Stop-ProxyRelay $relay }
        throw "Не удалось запустить Chrome: $($_.Exception.Message)"
    }

    Write-Ok "Окно открыто: $ProfileName"
    return [pscustomobject]@{ Name = $ProfileName; Process = $chromeProcess; Relay = $relay }
}

# --- разбор аргументов ------------------------------------------------------

if (-not $chrome) { throw 'Chrome не найден. Установите Google Chrome.' }
$bindings = Get-ProfileBindings
$table = Get-ProxyTable

if ($ListProxies) {
    Write-Step 'Прокси из proxies.json'
    Show-ProxyMenu $table | Out-Null
    Write-Step 'Привязки профилей'
    if ($bindings.Count -eq 0) { Write-Info 'profiles.json пуст: каждый профиль пойдёт через direct.' }
    foreach ($name in $bindings.Keys) {
        Write-Info "$name -> $($bindings[$name].Proxy)"
    }
    return
}

if ($Interactive) {
    Write-Host ''
    Write-Host '  chrome-lite' -ForegroundColor White

    $profileNames = @($bindings.Keys)
    if ($profileNames.Count -gt 0) {
        Write-Host ''
        Write-Host '  Профили:' -ForegroundColor White
        $n = 1
        foreach ($name in $profileNames) {
            Write-Host ("   {0,2}) {1,-14} {2}" -f $n, $name, $bindings[$name].Proxy) -ForegroundColor Gray
            $n++
        }
    }
    $answer = Read-Host "`n  Профиль (номер или имя, Enter = $(if ($Profile) { $Profile } else { 'clean' }))"
    if ($answer) {
        if ($answer -match '^\d+$' -and [int]$answer -ge 1 -and [int]$answer -le $profileNames.Count) {
            $Profile = $profileNames[[int]$answer - 1]
        } else {
            $Profile = $answer.Trim()
        }
    }
    if (-not $Profile) { $Profile = 'clean' }

    $rows = Show-ProxyMenu $table
    $defaultProxy = Get-EffectiveProxyName -ProfileName $Profile -Explicit $Proxy -Bindings $bindings
    $answer = Read-Host "`n  Прокси (номер или имя, Enter = $defaultProxy)"
    if ($answer) {
        if ($answer -match '^\d+$' -and [int]$answer -ge 1 -and [int]$answer -le $rows.Count) {
            $Proxy = $rows[[int]$answer - 1].Name
        } else {
            $Proxy = $answer.Trim()
        }
    } else {
        $Proxy = $defaultProxy
    }

    $answer = Read-Host '  Стереть cookie и историю перед запуском? (y/N)'
    if ($answer -match '^[yYдД]') { $Fresh = $true }
}

if ($All) {
    if ($bindings.Count -eq 0) { throw 'profiles.json пуст: нечего открывать. Добавьте профили.' }
    $plan = @()
    foreach ($name in $bindings.Keys) {
        $plan += [pscustomobject]@{ Profile = $name; Proxy = Get-EffectiveProxyName -ProfileName $name -Explicit $null -Bindings $bindings }
    }
} else {
    $profileName = if ($Profile) { $Profile } else { 'clean' }
    $plan = @([pscustomobject]@{
        Profile = $profileName
        Proxy   = Get-EffectiveProxyName -ProfileName $profileName -Explicit $Proxy -Bindings $bindings
    })
}

# --- запуск -----------------------------------------------------------------

$sessions = @()
foreach ($item in $plan) {
    $useFresh = [bool]$Fresh
    if (-not $useFresh -and $bindings.Contains($item.Profile) -and $bindings[$item.Profile].Fresh) { $useFresh = $true }

    $session = Start-ChromeSession -ProfileName $item.Profile -ProxyName $item.Proxy -TargetUrl $Url `
        -WipeProfile:([bool]$Wipe) -FreshProfile:([bool]$useFresh) -UseIncognito:([bool]$Incognito) `
        -StrictProxy:([bool]$Strict) -Dry:([bool]$DryRun)
    if ($session) { $sessions += $session }
}

if ($DryRun -or $sessions.Count -eq 0) { return }

# Держим посредники живыми, пока открыты окна этих профилей.
try {
    foreach ($session in $sessions) {
        Start-Sleep -Milliseconds 300
        if (-not $session.Process.HasExited) { $session.Process.WaitForExit() }
    }
} finally {
    foreach ($session in $sessions) {
        if ($session.Relay) { Stop-ProxyRelay $session.Relay }
    }
    if ($sessions.Count -gt 0) { Write-Info 'Посредники остановлены.' }
}
