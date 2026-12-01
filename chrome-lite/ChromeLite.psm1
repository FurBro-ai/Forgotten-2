# Общие функции chrome-lite: путь к Chrome, разбор прокси, локальный посредник, проверка IP.

$script:Root        = $PSScriptRoot
$script:ProxiesFile = Join-Path $PSScriptRoot 'proxies.json'
$script:UserAgent   = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36'

if ($PSVersionTable.PSVersion.Major -lt 6) {
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }
}

function Get-ChromeLiteRoot { return $script:Root }
function Set-UserAgent { param([string]$Value) if ($Value) { $script:UserAgent = $Value } }

function Write-Step { param([string]$Text) Write-Host ''; Write-Host "== $Text" -ForegroundColor Cyan }
function Write-Ok   { param([string]$Text) Write-Host "  [ OK ]  $Text" -ForegroundColor Green }
function Write-Warn { param([string]$Text) Write-Host "  [WARN]  $Text" -ForegroundColor Yellow }
function Write-Fail { param([string]$Text) Write-Host "  [FAIL]  $Text" -ForegroundColor Red }
function Write-Info { param([string]$Text) Write-Host "          $Text" -ForegroundColor DarkGray }

function Get-ChromePath {
    $candidates = @(
        (Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Google\Chrome\Application\chrome.exe'),
        (Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application\chrome.exe')
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) { return $candidate }
    }
    $key = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe'
    if (Test-Path $key) {
        $value = (Get-ItemProperty -Path $key).'(default)'
        if ($value -and (Test-Path -LiteralPath $value)) { return $value }
    }
    return $null
}

function Get-ChromeVersion {
    param([string]$Path)
    if (-not $Path) { return $null }
    try { return (Get-Item -LiteralPath $Path).VersionInfo.ProductVersion } catch { return $null }
}

# --- прокси ---------------------------------------------------------------

function Get-ProxyTable {
    if (-not (Test-Path -LiteralPath $script:ProxiesFile)) { return @{} }
    try {
        $obj = (Get-Content -LiteralPath $script:ProxiesFile -Raw -Encoding UTF8) | ConvertFrom-Json
    } catch {
        throw "proxies.json содержит ошибку JSON: $($_.Exception.Message)"
    }
    $table = @{}
    foreach ($property in $obj.PSObject.Properties) { $table[$property.Name] = $property.Value }
    return $table
}

# Приводит имя из proxies.json или строку вида socks5://user:pass@host:1080 к объекту.
function Resolve-ProxySpec {
    param([string]$Name)

    if ([string]::IsNullOrWhiteSpace($Name)) { return $null }
    if ($Name -in @('direct', 'none', 'off')) { return $null }

    if ($Name -match '^[a-zA-Z][a-zA-Z0-9+.-]*://') {
        $uri = $null
        if (-not [uri]::TryCreate($Name, [UriKind]::Absolute, [ref]$uri)) {
            throw "Не удалось разобрать адрес прокси: $Name"
        }
        $userName = ''
        $password = ''
        if ($uri.UserInfo) {
            $parts = $uri.UserInfo.Split(':', 2)
            $userName = [uri]::UnescapeDataString($parts[0])
            if ($parts.Count -gt 1) { $password = [uri]::UnescapeDataString($parts[1]) }
        }
        return New-ProxySpec -Type $uri.Scheme -ServerHost $uri.Host -Port $uri.Port -Username $userName -Password $password -Name $Name
    }

    if ($Name -match '^[^\s:]+:\d{1,5}$') {
        $parts = $Name.Split(':')
        return New-ProxySpec -Type 'http' -ServerHost $parts[0] -Port ([int]$parts[1]) -Username '' -Password '' -Name $Name
    }

    $table = Get-ProxyTable
    if (-not $table.ContainsKey($Name)) {
        $known = @($table.Keys | Sort-Object)
        if ($known -notcontains 'direct') { $known = @('direct') + $known }
        throw "Прокси '$Name' нет в proxies.json. Доступные: $($known -join ', ')"
    }
    $entry = $table[$Name]
    if ($null -eq $entry) { return $null }
    return New-ProxySpec -Type $entry.type -ServerHost $entry.host -Port ([int]$entry.port) `
        -Username ([string]$entry.username) -Password ([string]$entry.password) -Name $Name
}

function New-ProxySpec {
    param([string]$Type, [string]$ServerHost, [int]$Port, [string]$Username, [string]$Password, [string]$Name,
          [bool]$Hosting = $false, [int]$LatencyMs = 0, [string]$Country = '')

    $Type = if ($Type) { $Type.Trim().ToLower() } else { 'http' }
    if ($Type -notin @('http', 'https', 'socks5')) {
        throw "Прокси '$Name': поддерживаются только http, https и socks5 (получено '$Type')."
    }
    $ServerHost = ($ServerHost -as [string])
    if ($ServerHost) { $ServerHost = $ServerHost.Trim().Trim('[', ']') }
    if (-not $ServerHost -or $ServerHost -match '[/@?#\\\s]') {
        throw "Прокси '$Name': укажите host без протокола, пути и пробелов."
    }
    if ($Port -lt 1 -or $Port -gt 65535) {
        throw "Прокси '$Name': порт должен быть от 1 до 65535."
    }
    if ($Password -and -not $Username) {
        throw "Прокси '$Name': пароль указан без логина."
    }

    return [pscustomobject]@{
        Name     = if ($Name) { $Name } else { "${Type}://${ServerHost}:$Port" }
        Type     = $Type
        Host     = $ServerHost
        Port     = $Port
        Username  = if ($Username) { $Username } else { '' }
        Password  = if ($Password) { $Password } else { '' }
        Hosting   = $Hosting
        LatencyMs = $LatencyMs
        Country   = $Country
    }
}

function Test-ProxySpecComplete {
    param($Spec)
    if ($null -eq $Spec) { return $false }
    return ($Spec.Host -and $Spec.Port -gt 0)
}

function Get-ProxyLabel {
    param($Spec)
    if ($null -eq $Spec) { return 'direct (без прокси)' }
    $auth = if ($Spec.Username) { ' с авторизацией' } else { '' }
    return "$($Spec.Type)://$($Spec.Host):$($Spec.Port)$auth"
}

# --- локальный посредник ---------------------------------------------------

function Get-PythonPath {
    $venv = Join-Path (Split-Path $script:Root -Parent) '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venv) { return $venv }
    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    return $null
}

# Поднимает ретранслятор, который добавляет авторизацию к прокси и умеет socks5.
# Chrome не умеет передавать логин/пароль прокси через --proxy-server, поэтому нужен он.
function Start-ProxyRelay {
    param($Spec)

    if (-not (Test-ProxySpecComplete $Spec)) { throw 'Прокси не настроен: пустой host или порт.' }

    $python = Get-PythonPath
    if (-not $python) { throw 'Не найден Python. Нужен .venv проекта или python в PATH.' }

    $script = Join-Path $script:Root 'Proxy-Relay.py'
    if (-not (Test-Path -LiteralPath $script)) { throw "Не найден файл посредника: $script" }

    $stem = Join-Path ([IO.Path]::GetTempPath()) ('chrome-lite-relay-' + [guid]::NewGuid().ToString('N'))
    $specFile = "$stem.json"
    $outFile = "$stem.out"
    $errFile = "$stem.err"

    $payload = @{
        type     = $Spec.Type
        host     = $Spec.Host
        port     = [int]$Spec.Port
        username = $Spec.Username
        password = $Spec.Password
    } | ConvertTo-Json -Compress
    [IO.File]::WriteAllText($specFile, $payload, (New-Object Text.UTF8Encoding($false)))

    # Start-Process не экранирует пробелы в путях, поэтому строка аргументов собирается вручную.
    $argumentLine = '"{0}" --spec "{1}"' -f $script, $specFile
    $process = Start-Process -FilePath $python -ArgumentList $argumentLine `
        -PassThru -WindowStyle Hidden -RedirectStandardOutput $outFile -RedirectStandardError $errFile

    $deadline = (Get-Date).AddSeconds(15)
    $uri = $null
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 100
        if (Test-Path -LiteralPath $outFile) {
            $text = Get-Content -LiteralPath $outFile -Raw -ErrorAction SilentlyContinue
            if ($text -match 'PORT\s+(\d+)') { $uri = "http://127.0.0.1:$($matches[1])"; break }
        }
        if ($process.HasExited) { break }
    }

    if (-not $uri) {
        $details = ''
        if (Test-Path -LiteralPath $errFile) { $details = (Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue) }
        try { if (-not $process.HasExited) { $process.Kill() } } catch { }
        Remove-Item -LiteralPath $specFile, $outFile, $errFile -Force -ErrorAction SilentlyContinue
        throw "Локальный посредник не запустился. $details"
    }

    Remove-Item -LiteralPath $specFile -Force -ErrorAction SilentlyContinue

    return [pscustomobject]@{ Process = $process; Uri = $uri; OutFile = $outFile; ErrFile = $errFile }
}

function Stop-ProxyRelay {
    param($Relay)
    if ($null -eq $Relay) { return }
    try { if (-not $Relay.Process.HasExited) { $Relay.Process.Kill() } } catch { }
    try { $Relay.Process.WaitForExit(2000) | Out-Null } catch { }
    foreach ($file in @($Relay.OutFile, $Relay.ErrFile)) {
        if ($file) { Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue }
    }
}

# --- сеть -----------------------------------------------------------------

function Invoke-WebText {
    param([string]$Uri, $ProxyUri, [int]$TimeoutSec = 15)
    $params = @{
        Uri             = $Uri
        UseBasicParsing = $true
        TimeoutSec      = $TimeoutSec
        UserAgent       = $script:UserAgent
        ErrorAction     = 'Stop'
    }
    if ($ProxyUri) { $params.Proxy = $ProxyUri }
    $response = Invoke-WebRequest @params
    if ($response.Content -is [byte[]]) { return [Text.Encoding]::UTF8.GetString($response.Content) }
    return [string]$response.Content
}

function New-IpInfo {
    return [pscustomobject]@{
        Ip = $null; Country = $null; City = $null; Isp = $null; Asn = $null; Source = $null; Error = $null
        Hosting = $false; ProxyFlag = $false; Mobile = $false
    }
}

# Возвращает внешний IP и геоданные. Пробует несколько сервисов, чтобы не зависеть от одного.
function Get-PublicIpInfo {
    param($ProxyUri, [int]$TimeoutSec = 15)

    $errors = New-Object System.Collections.Generic.List[string]

    try {
        $json = (Invoke-WebText -Uri 'http://ip-api.com/json/?fields=status,country,city,isp,org,as,query,hosting,proxy,mobile' -ProxyUri $ProxyUri -TimeoutSec $TimeoutSec) | ConvertFrom-Json
        if ($json.status -eq 'success' -and $json.query) {
            $info = New-IpInfo
            $info.Ip = $json.query
            $info.Country = $json.country
            $info.City = $json.city
            $info.Isp = $json.isp
            $info.Asn = $json.as
            $info.Hosting = [bool]$json.hosting
            $info.ProxyFlag = [bool]$json.proxy
            $info.Mobile = [bool]$json.mobile
            $info.Source = 'ip-api.com'
            return $info
        }
        $errors.Add('ip-api.com: пустой ответ')
    } catch { $errors.Add("ip-api.com: $($_.Exception.Message)") }

    try {
        $text = Invoke-WebText -Uri 'https://www.cloudflare.com/cdn-cgi/trace' -ProxyUri $ProxyUri -TimeoutSec $TimeoutSec
        $map = @{}
        foreach ($line in ($text -split "`n")) {
            if ($line -match '^([^=]+)=(.*)$') { $map[$matches[1]] = $matches[2].Trim() }
        }
        if ($map['ip']) {
            $info = New-IpInfo
            $info.Ip = $map['ip']
            $info.Country = $map['loc']
            $info.Source = 'cloudflare.com'
            return $info
        }
        $errors.Add('cloudflare.com: нет поля ip')
    } catch { $errors.Add("cloudflare.com: $($_.Exception.Message)") }

    try {
        $json = (Invoke-WebText -Uri 'https://api.ipify.org?format=json' -ProxyUri $ProxyUri -TimeoutSec $TimeoutSec) | ConvertFrom-Json
        if ($json.ip) {
            $info = New-IpInfo
            $info.Ip = $json.ip
            $info.Source = 'api.ipify.org'
            return $info
        }
        $errors.Add('api.ipify.org: пустой ответ')
    } catch { $errors.Add("api.ipify.org: $($_.Exception.Message)") }

    $info = New-IpInfo
    $info.Error = ($errors -join '; ')
    return $info
}

# Статус: present (есть IPv6), absent (только IPv4), unknown (проверить не удалось).
function Get-Ipv6Info {
    param([int]$TimeoutSec = 12)
    try {
        $json = (Invoke-WebText -Uri 'https://api64.ipify.org?format=json' -TimeoutSec $TimeoutSec) | ConvertFrom-Json
        if ($json.ip -and $json.ip -match ':') { return [pscustomobject]@{ Status = 'present'; Ip = [string]$json.ip; Error = $null } }
        return [pscustomobject]@{ Status = 'absent'; Ip = $null; Error = $null }
    } catch {
        return [pscustomobject]@{ Status = 'unknown'; Ip = $null; Error = $_.Exception.Message }
    }
}

function Get-HttpStatus {
    param([string]$Uri, $ProxyUri, [int]$TimeoutSec = 20)
    $params = @{
        Uri                = $Uri
        UseBasicParsing    = $true
        TimeoutSec         = $TimeoutSec
        MaximumRedirection = 5
        UserAgent          = $script:UserAgent
        ErrorAction        = 'Stop'
    }
    if ($ProxyUri) { $params.Proxy = $ProxyUri }
    try {
        $response = Invoke-WebRequest @params
        return [pscustomobject]@{ Status = [int]$response.StatusCode; Error = $null }
    } catch {
        $status = $null
        $response = $_.Exception.Response
        if ($response) {
            try { $status = [int]$response.StatusCode } catch {
                try { $status = [int]$response.StatusCode.value__ } catch { }
            }
        }
        return [pscustomobject]@{ Status = $status; Error = $_.Exception.Message }
    }
}

Export-ModuleMember -Function *
