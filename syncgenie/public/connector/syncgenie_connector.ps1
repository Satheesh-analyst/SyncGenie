# SyncGenie Connector: runs on the computer with TallyPrime and passes requests from your ERPNext site to Tally.
#
#   Install or change the key:  powershell -ExecutionPolicy Bypass -File syncgenie_connector.ps1 -Setup -Site https://your-site
#   Remove:                     powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\SyncGenie\syncgenie_connector.ps1" -Remove
#
# It makes outgoing connections to your own site only, and talks to TallyPrime on this computer only (127.0.0.1).
# No port is opened and no administrator is needed. The key is stored encrypted for this Windows user.
# It starts when this user signs in to Windows. What it does is in connector.log, without any business data.
param([switch]$Setup, [switch]$Remove, [string]$Site = "", [int]$Port = 9000, [string]$Folder = "", [switch]$NoStart, [int]$StopAfter = 0)

$ErrorActionPreference = "Stop"
$Version = "1.0"
if (-not $Folder) { $Folder = Join-Path $env:LOCALAPPDATA "SyncGenie" }
$Config = Join-Path $Folder "connector.json"
$Log = Join-Path $Folder "connector.log"
$Shortcut = Join-Path ([Environment]::GetFolderPath("Startup")) "SyncGenie Connector.lnk"
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
[Net.ServicePointManager]::Expect100Continue = $false

function Write-Line([string]$Text) {
    if ((Test-Path $Log) -and (Get-Item $Log).Length -gt 500KB) { Move-Item $Log "$Log.old" -Force }
    Add-Content -Path $Log -Value ("{0:yyyy-MM-dd HH:mm:ss}  {1}" -f (Get-Date), $Text) -Encoding UTF8
}

function Get-Hash([string]$Text) {
    $sha = [Security.Cryptography.SHA256]::Create()
    return ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text))) -replace "-", "").ToLower()
}

function Get-ComputerId {
    $id = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Cryptography").MachineGuid
    return Get-Hash "SyncGenie $id"
}

# http without encryption would show the key and the books to the network: only for a server in the own network
function Test-Site([string]$Address) {
    $uri = $null
    if (-not [Uri]::TryCreate($Address, [UriKind]::Absolute, [ref]$uri)) { return $false }
    if ($uri.Scheme -eq "https") { return $true }
    return $uri.Scheme -eq "http" -and $uri.Host -match '^(localhost|127\.0\.0\.1|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+|[^.]+\.localhost)$'
}

function Read-All($Stream) {
    $memory = New-Object IO.MemoryStream
    $Stream.CopyTo($memory)
    $Stream.Dispose()
    return , $memory.ToArray()
}

# POST, returns the bytes of the answer
function Send-Bytes([string]$Url, [byte[]]$Body, [string]$Type, [int]$Seconds, [hashtable]$Headers, [bool]$Local) {
    $request = [Net.HttpWebRequest]::Create($Url)
    $request.Method = "POST"
    $request.ContentType = $Type
    $request.Timeout = $Seconds * 1000
    $request.ReadWriteTimeout = $Seconds * 1000
    $request.AllowAutoRedirect = $false
    if ($Local) { $request.Proxy = $null } else { $request.Accept = "application/json" }
    foreach ($name in $Headers.Keys) { $request.Headers.Add($name, $Headers[$name]) }
    $request.ContentLength = $Body.Length
    $out = $request.GetRequestStream()
    $out.Write($Body, 0, $Body.Length)
    $out.Close()
    $response = $request.GetResponse()
    try {
        if ([int]$response.StatusCode -ne 200) { throw "The site sent status $([int]$response.StatusCode) (a redirect?). Use the exact address of the site." }
        return , (Read-All $response.GetResponseStream())
    } finally { $response.Close() }
}

function Invoke-Site([string]$Method, [hashtable]$Values, [int]$Seconds = 40) {
    $json = ConvertTo-Json $Values -Compress
    $bytes = Send-Bytes "$($script:Address)/api/method/syncgenie.connector.$Method" ([Text.Encoding]::UTF8.GetBytes($json)) "application/json; charset=utf-8" $Seconds @{ "X-SyncGenie-Key" = $script:Key } $false
    return (ConvertFrom-Json ([Text.Encoding]::UTF8.GetString($bytes))).message
}

function Compress-Bytes([byte[]]$Bytes) {
    $memory = New-Object IO.MemoryStream
    $zip = New-Object IO.Compression.GZipStream($memory, [IO.Compression.CompressionMode]::Compress)
    $zip.Write($Bytes, 0, $Bytes.Length)
    $zip.Close()
    return [Convert]::ToBase64String($memory.ToArray())
}

# state: ok | closed (Tally never got it) | timeout | broken
function Invoke-Tally($Job) {
    try {
        $reply = Send-Bytes "http://127.0.0.1:$($script:TallyPort)" ([Convert]::FromBase64String($Job.xml)) "text/xml; charset=utf-8" ([int]$Job.timeout) @{} $true
        return @{ id = $Job.id; state = "ok"; body = (Compress-Bytes $reply) }
    } catch {
        $problem = $_.Exception
        while ($problem -and $problem -isnot [Net.WebException]) { $problem = $problem.InnerException }
        $state = "broken"
        if ($problem) {
            if ($problem.Status -in "ConnectFailure", "NameResolutionFailure") { $state = "closed" }
            elseif ($problem.Status -eq "Timeout") { $state = "timeout" }
        }
        return @{ id = $Job.id; state = $state; body = "" }
    }
}

# What the site answered, in words; "" = no connection
function Get-Refusal($ErrorRecord) {
    $problem = $ErrorRecord.Exception
    while ($problem -and $problem -isnot [Net.WebException]) { $problem = $problem.InnerException }
    if (-not $problem -or -not $problem.Response) { return "" }
    $text = [Text.Encoding]::UTF8.GetString((Read-All $problem.Response.GetResponseStream()))
    if ($text -match "KEY_WRONG") { return "The key is not valid (any more). Make a new one in SyncGenie > Setup > Connection, then run the setup again." }
    if ($text -match "OTHER_COMPUTER") { return "This key is already used on another computer. Make a new one in SyncGenie > Setup > Connection, then run the setup again." }
    return "The site answered with an error (status $([int]$problem.Response.StatusCode)). Is SyncGenie installed there, and is the address right?"
}

function Read-Config {
    $saved = Get-Content $Config -Raw -Encoding UTF8 | ConvertFrom-Json
    $script:Address = $saved.site
    $script:TallyPort = [int]$saved.port
    $secure = ConvertTo-SecureString $saved.key
    $script:Key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
}

function Stop-Running {
    $mine = Join-Path $Folder "syncgenie_connector.ps1"
    Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -and $_.CommandLine.Contains("-File `"$mine`"") } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if ($Remove) {
    Stop-Running
    if (Test-Path $Shortcut) { Remove-Item $Shortcut }
    foreach ($name in "connector.json", "connector.log", "connector.log.old", "syncgenie_connector.ps1") {
        $file = Join-Path $Folder $name
        if (Test-Path $file) { Remove-Item $file }
    }
    Write-Host "The SyncGenie Connector is removed from this computer. Delete its key in SyncGenie > Setup > Connection too."
    exit 0
}

if ($Setup) {
    $Site = $Site.Trim().TrimEnd("/")
    if (-not (Test-Site $Site)) { Write-Host "Give the address of your ERPNext site, for example: -Site https://erp.example.com (https is needed outside your own network)." -ForegroundColor Red; exit 1 }
    if ($env:SYNCGENIE_KEY) { $secure = ConvertTo-SecureString $env:SYNCGENIE_KEY -AsPlainText -Force }
    else { $secure = Read-Host "Paste the connection key from SyncGenie > Setup > Connection (it is not shown), then press Enter" -AsSecureString }
    $script:Address = $Site
    $script:Key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)).Trim()
    if ($script:Key -notmatch '^sgk_[\w-]{40,}$') { Write-Host "That is not a SyncGenie key. It starts with sgk_" -ForegroundColor Red; exit 1 }
    Stop-Running
    New-Item -ItemType Directory -Force $Folder | Out-Null
    try { $first = Invoke-Site "poll" @{ computer = $env:COMPUTERNAME; computer_id = (Get-ComputerId); version = $Version } }
    catch {
        $why = Get-Refusal $_
        if (-not $why) { $why = "$Site cannot be reached from this computer: $($_.Exception.Message)" }
        Write-Host $why -ForegroundColor Red
        exit 1
    }
    $encrypted = ConvertFrom-SecureString (ConvertTo-SecureString $script:Key -AsPlainText -Force)
    ConvertTo-Json @{ site = $Site; port = $Port; key = $encrypted } | Set-Content $Config -Encoding UTF8
    $target = Join-Path $Folder "syncgenie_connector.ps1"
    if ($PSCommandPath -ne $target) { Copy-Item $PSCommandPath $target -Force; Unblock-File $target }
    if (-not $NoStart) {
        $arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$target`""
        $link = (New-Object -ComObject WScript.Shell).CreateShortcut($Shortcut)
        $link.TargetPath = "powershell.exe"
        $link.Arguments = $arguments
        $link.WindowStyle = 7
        $link.Save()
        Start-Process powershell.exe -ArgumentList $arguments -WindowStyle Hidden
    }
    Write-Host "Connected to $Site. The connector runs now, and starts by itself when you sign in to Windows." -ForegroundColor Green
    $open = New-Object Net.Sockets.TcpClient
    try { $open.Connect("127.0.0.1", $Port); Write-Host "TallyPrime answers on port $Port." -ForegroundColor Green }
    catch { Write-Host "TallyPrime does not answer on port $Port yet. Open it, and switch its server on under F1 > Settings > Connectivity." -ForegroundColor Yellow }
    finally { $open.Close() }
    exit 0
}

# ---------------------------------------------------------------- running
if (-not (Test-Path $Config)) { Write-Host "Not set up yet. Run this file with -Setup -Site https://your-site"; exit 1 }
$created = $false
try { $mutex = New-Object Threading.Mutex($true, ("Global\SyncGenieConnector" + (Get-Hash $Folder.ToLower()).Substring(0, 12)), [ref]$created) } catch { exit 0 }
if (-not $created) { exit 0 }  # already running
Read-Config
$me = @{ computer = $env:COMPUTERNAME; computer_id = (Get-ComputerId) }
Write-Line "Started, version $Version, for $($script:Address)"
$job = $null
$answer = $null
$wait = 2
$last = ""
$began = Get-Date
while ($StopAfter -eq 0 -or ((Get-Date) - $began).TotalSeconds -lt $StopAfter) {
    try {
        if ($job -and $job.id) { $answer = Invoke-Tally $job; $job = $null }
        if ($answer) { $job = Invoke-Site "answer" ($answer + $me) 300; $answer = $null }
        else { $job = Invoke-Site "poll" ($me + @{ version = $Version }) }
        if ($last) { Write-Line "Connected again"; $last = "" }
        $wait = 2
    } catch {
        $answer = $null  # the site stopped waiting for it; it looks in Tally before it sends anything again
        $job = $null
        $why = Get-Refusal $_
        if (-not $why) { $why = "The site cannot be reached: $($_.Exception.Message)" }
        if ($why -ne $last) { Write-Line $why; $last = $why }
        $wait = [Math]::Min($wait * 2, 60)
    }
    if (-not ($job -and $job.id)) { Start-Sleep -Seconds $wait }
}
