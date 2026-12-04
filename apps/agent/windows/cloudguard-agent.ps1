<#
CloudGuard agent for Windows (Windows Server 2016+ / Windows 10+, Windows PowerShell 5.1 or PowerShell 7).

Speaks the same HTTPS protocol as the Linux agent. Collects host metrics (CPU and per-core use, memory,
page file, disks, disk I/O, network, TCP states), the busiest processes, Windows services (auto-start
services that stopped, IIS, SQL Server) and Error/Critical/Warning events from the System and
Application event logs.

  cloudguard-agent.ps1 enroll -Url https://cloudguard.example.com -Token cge_... [-CaFile C:\path\ca.pem] [-NoLogs] [-NoProcesses]
  cloudguard-agent.ps1 run        # what the scheduled task runs
  cloudguard-agent.ps1 status
  cloudguard-agent.ps1 once       # collect one sample and print it (no network)
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)][ValidateSet('run', 'enroll', 'status', 'once')][string]$Command = 'run',
    [string]$Url,
    [string]$Token,
    [string]$CaFile,
    [switch]$NoLogs,
    [switch]$NoProcesses
)

$ErrorActionPreference = 'Stop'
$VERSION = '0.3.0'
$Root = if ($env:CLOUDGUARD_HOME) { $env:CLOUDGUARD_HOME } else { Join-Path $env:ProgramData 'CloudGuard' }
$ConfigPath = Join-Path $Root 'agent.json'
$StatePath = Join-Path $Root 'state.json'
$LogPath = Join-Path $Root 'agent.log'
$SensitiveArg = @('pass', 'secret', 'token', 'key', 'auth', 'credential', 'pwd')
$IsWin = ($PSVersionTable.PSEdition -eq 'Desktop') -or $IsWindows

# ---------------------------------------------------------------- HTTPS with an optional pinned CA
if (-not ('CgHttp' -as [type])) {
    Add-Type -IgnoreWarnings -TypeDefinition @'
using System;
using System.IO;
using System.Net;
using System.Net.Security;
using System.Security.Cryptography.X509Certificates;
using System.Text;

public static class CgHttp {
    public static X509Certificate2 Ca;

    // The system trust store is always honoured. A pinned CA (-CaFile) additionally accepts a chain that
    // ends at exactly that certificate, so a self-signed server works without trusting it machine-wide.
    // A host name mismatch is never accepted.
    static bool Validate(object sender, X509Certificate cert, X509Chain chain, SslPolicyErrors errors) {
        if (errors == SslPolicyErrors.None) return true;
        if (Ca == null || cert == null || (errors & ~SslPolicyErrors.RemoteCertificateChainErrors) != 0) return false;
        X509Certificate2 leaf = new X509Certificate2(cert);
        if (leaf.Thumbprint == Ca.Thumbprint) return leaf.NotAfter > DateTime.Now && leaf.NotBefore < DateTime.Now;
        X509Chain ch = new X509Chain();
        ch.ChainPolicy.RevocationMode = X509RevocationMode.NoCheck;
        ch.ChainPolicy.VerificationFlags = X509VerificationFlags.AllowUnknownCertificateAuthority;
        ch.ChainPolicy.ExtraStore.Add(Ca);
        if (!ch.Build(leaf)) return false;
        foreach (X509ChainStatus s in ch.ChainStatus) {
            if (s.Status != X509ChainStatusFlags.NoError && s.Status != X509ChainStatusFlags.UntrustedRoot) return false;
        }
        X509Certificate2 root = ch.ChainElements[ch.ChainElements.Count - 1].Certificate;
        return root.Thumbprint == Ca.Thumbprint;
    }

    public static int Send(string method, string url, string auth, string json, out string text) {
        HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
        req.Method = method;
        req.Timeout = 20000;
        req.ReadWriteTimeout = 20000;
        req.UserAgent = "cloudguard-agent-windows";
        req.Accept = "application/json";
        req.ServerCertificateValidationCallback = Validate;
        if (!string.IsNullOrEmpty(auth)) req.Headers["Authorization"] = "Bearer " + auth;
        if (json != null) {
            byte[] body = Encoding.UTF8.GetBytes(json);
            req.ContentType = "application/json";
            req.ContentLength = body.Length;
            using (Stream s = req.GetRequestStream()) { s.Write(body, 0, body.Length); }
        }
        HttpWebResponse resp;
        try {
            resp = (HttpWebResponse)req.GetResponse();
        } catch (WebException ex) {
            resp = ex.Response as HttpWebResponse;
            if (resp == null) throw;
        }
        using (resp) {
            using (StreamReader r = new StreamReader(resp.GetResponseStream(), Encoding.UTF8)) { text = r.ReadToEnd(); }
            return (int)resp.StatusCode;
        }
    }
}
'@
}
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

function Write-AgentLog([string]$Level, [string]$Msg) {
    $line = '{0} {1} {2}' -f (Get-Date).ToUniversalTime().ToString('s'), $Level.ToUpper(), $Msg
    if ($Command -ne 'run') { Write-Host $line; return }
    try {
        if ((Test-Path $LogPath) -and (Get-Item $LogPath).Length -gt 5MB) { Move-Item $LogPath "$LogPath.1" -Force }
        Add-Content -Path $LogPath -Value $line -Encoding UTF8
    } catch { }
}

function ConvertTo-CgJson($Obj) { ConvertTo-Json -InputObject $Obj -Depth 8 -Compress }

function Invoke-Cg([string]$Method, [string]$Path, $Body, [string]$BaseUrl, [string]$Credential) {
    $json = if ($null -ne $Body) { ConvertTo-CgJson $Body } else { $null }
    $text = $null
    $status = [CgHttp]::Send($Method, $BaseUrl.TrimEnd('/') + $Path, $Credential, $json, [ref]$text)
    $data = $null
    if ($text) { try { $data = $text | ConvertFrom-Json } catch { } }
    if ($status -ge 400) {
        $detail = if ($data -and $data.detail) { $data.detail } else { $text }
        $e = New-Object System.Exception("HTTP $status $detail")
        $e.Data['status'] = $status
        throw $e
    }
    return $data
}

function Set-PinnedCa([string]$Path) {
    if ($Path) { [CgHttp]::Ca = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 -ArgumentList $Path }
}

# ---------------------------------------------------------------- helpers
function Get-Num($v) { if ($null -eq $v) { return $null }; return [double]$v }
function Limit-Pct($v) { if ($null -eq $v) { return $null }; return [math]::Round([math]::Min(100, [math]::Max(0, [double]$v)), 1) }
function Try-Cim([string]$Class, [string]$Filter) {
    try {
        if ($Filter) { return @(Get-CimInstance -ClassName $Class -Filter $Filter -ErrorAction Stop) }
        return @(Get-CimInstance -ClassName $Class -ErrorAction Stop)
    } catch { return @() }
}

function Protect-CommandLine([string]$Cmd) {
    if (-not $Cmd) { return $null }
    $tokens = [regex]::Matches($Cmd, '"[^"]*"|\S+') | Select-Object -First 12 | ForEach-Object { $_.Value }
    $out = New-Object System.Collections.Generic.List[string]
    $hideNext = $false
    foreach ($a in $tokens) {
        $low = $a.ToLower()
        if ($hideNext) { $out.Add('***'); $hideNext = $false; continue }
        $sensitive = $false
        foreach ($k in $SensitiveArg) { if ($low.Contains($k)) { $sensitive = $true; break } }
        if ($sensitive) {
            if ($a.Contains('=')) { $out.Add($a.Split('=')[0] + '=***') }
            elseif ($a -match '^([-/][^:\\]+):.') { $out.Add($Matches[1] + ':***') }
            else { $out.Add($a); $hideNext = $a.StartsWith('-') -or $a.StartsWith('/') }
            continue
        }
        if ($a.Contains('://') -and $a.Contains('@')) { $a = $a.Split(@('://'), 2, 'None')[0] + '://***@' + $a.Substring($a.LastIndexOf('@') + 1) }
        $out.Add($a)
    }
    $s = $out -join ' '
    if ($s.Length -gt 300) { $s = $s.Substring(0, 300) }
    return $s
}

function Get-HostInfo {
    $os = Try-Cim 'Win32_OperatingSystem' | Select-Object -First 1
    $ips = @()
    try {
        $ips = @(Get-NetIPAddress -ErrorAction Stop | Where-Object { $_.IPAddress -notmatch '^(127\.|::1$|fe80:|169\.254\.)' } | ForEach-Object { $_.IPAddress.Split('%')[0] })
    } catch {
        try { $ips = @([Net.Dns]::GetHostAddresses([Net.Dns]::GetHostName()) | Where-Object { -not $_.IsIPv6LinkLocal -and -not [Net.IPAddress]::IsLoopback($_) } | ForEach-Object { $_.ToString() }) } catch { }
    }
    $name = if ($env:COMPUTERNAME) { $env:COMPUTERNAME } else { [Net.Dns]::GetHostName() }
    return [ordered]@{
        hostname      = $name.ToLower()
        os_name       = if ($os) { [string]$os.Caption } else { 'Windows' }
        os_version    = if ($os) { [string]$os.Version } else { $null }
        kernel        = if ($os) { 'NT ' + [string]$os.BuildNumber } else { $null }
        arch          = if ($env:PROCESSOR_ARCHITECTURE) { $env:PROCESSOR_ARCHITECTURE.ToLower() } else { $null }
        agent_version = $VERSION
        platform      = 'windows'
        ip_addresses  = @($ips | Select-Object -Unique -First 32)
    }
}

# ---------------------------------------------------------------- metrics
function Get-Processes([int]$Cores) {
    $perf = Try-Cim 'Win32_PerfFormattedData_PerfProc_Process' | Where-Object { $_.Name -ne '_Total' -and $_.Name -ne 'Idle' -and $_.IDProcess -gt 0 }
    $top = @($perf | Sort-Object -Property @{ Expression = { [double]$_.PercentProcessorTime }; Descending = $true }, @{ Expression = { [double]$_.WorkingSetPrivate }; Descending = $true } | Select-Object -First 15)
    if (-not $top) { return @{ total = $null; items = @() } }
    $cmd = @{}
    foreach ($p in (Try-Cim 'Win32_Process')) { $cmd[[int]$p.ProcessId] = $p.CommandLine }
    $owner = @{}
    try { foreach ($p in (Get-Process -IncludeUserName -ErrorAction Stop)) { $owner[$p.Id] = $p.UserName } } catch { }
    $items = foreach ($p in $top) {
        $procId = [int]$p.IDProcess
        [ordered]@{
            pid   = $procId
            name  = ([string]$p.Name -replace '#\d+$', '')
            cmd   = Protect-CommandLine $cmd[$procId]
            user  = if ($owner[$procId]) { ([string]$owner[$procId]).Substring(0, [math]::Min(64, ([string]$owner[$procId]).Length)) } else { $null }
            cpu   = [math]::Round([double]$p.PercentProcessorTime / [math]::Max(1, $Cores), 1)
            rss   = [long]$p.WorkingSetPrivate
            state = 'running'
        }
    }
    return @{ total = @($perf).Count; items = @($items) }
}

function Get-Sample([bool]$WithProcesses) {
    $now = (Get-Date).ToUniversalTime().ToString('o')
    $cpu = Try-Cim 'Win32_PerfFormattedData_PerfOS_Processor'
    $total = $cpu | Where-Object { $_.Name -eq '_Total' } | Select-Object -First 1
    $coreRows = @($cpu | Where-Object { $_.Name -ne '_Total' } | Sort-Object { $n = 0; [void][int]::TryParse(($_.Name -split ',')[-1], [ref]$n); $n })
    $os = Try-Cim 'Win32_OperatingSystem' | Select-Object -First 1
    $memPerf = Try-Cim 'Win32_PerfFormattedData_PerfOS_Memory' | Select-Object -First 1
    $sys = Try-Cim 'Win32_PerfFormattedData_PerfOS_System' | Select-Object -First 1
    $page = Try-Cim 'Win32_PageFileUsage'

    $s = [ordered]@{ ts = $now }
    if ($total) {
        $s.cpu_percent = Limit-Pct $total.PercentProcessorTime
        $s.cpu_breakdown = [ordered]@{
            user = Limit-Pct $total.PercentUserTime; system = Limit-Pct $total.PercentPrivilegedTime
            irq = Limit-Pct $total.PercentInterruptTime; idle = Limit-Pct $total.PercentIdleTime
        }
    }
    $s.cores = @($coreRows | ForEach-Object { Limit-Pct $_.PercentProcessorTime })
    if ($os) {
        $memTotal = [long]$os.TotalVisibleMemorySize * 1024
        $memAvail = [long]$os.FreePhysicalMemory * 1024
        if ($memPerf -and $memPerf.AvailableBytes) { $memAvail = [long]$memPerf.AvailableBytes }
        $s.mem_total = $memTotal; $s.mem_available = $memAvail; $s.mem_used = [math]::Max(0, $memTotal - $memAvail)
        $s.mem_percent = if ($memTotal -gt 0) { Limit-Pct (100.0 * $s.mem_used / $memTotal) } else { $null }
        $s.uptime_seconds = [long]((Get-Date) - $os.LastBootUpTime).TotalSeconds
    }
    if ($memPerf) {
        $standby = [long]$memPerf.StandbyCacheCoreBytes + [long]$memPerf.StandbyCacheNormalPriorityBytes + [long]$memPerf.StandbyCacheReserveBytes
        $s.mem_cached = if ($standby -gt 0) { $standby } else { [long]$memPerf.CacheBytes }
    }
    if ($page) {
        $pt = [long](($page | Measure-Object -Property AllocatedBaseSize -Sum).Sum) * 1MB
        $pu = [long](($page | Measure-Object -Property CurrentUsage -Sum).Sum) * 1MB
        $s.swap_total = $pt; $s.swap_used = $pu
        $s.swap_percent = if ($pt -gt 0) { Limit-Pct (100.0 * $pu / $pt) } else { 0 }
    }
    if ($sys) { $s.procs_total = [int]$sys.Processes }

    $s.disks = @(Try-Cim 'Win32_LogicalDisk' 'DriveType=3' | Where-Object { $_.Size -gt 0 } | ForEach-Object {
            $used = [long]$_.Size - [long]$_.FreeSpace
            [ordered]@{ mount = "$($_.DeviceID)\"; fstype = $_.FileSystem; device = $_.DeviceID; total = [long]$_.Size; used = $used; percent = Limit-Pct (100.0 * $used / [long]$_.Size) }
        })
    $s.disk_io = @(Try-Cim 'Win32_PerfFormattedData_PerfDisk_PhysicalDisk' | Where-Object { $_.Name -ne '_Total' } | ForEach-Object {
            [ordered]@{
                name = ([string]$_.Name).Substring(0, [math]::Min(64, ([string]$_.Name).Length))
                read_bps = [double]$_.DiskReadBytesPersec; write_bps = [double]$_.DiskWriteBytesPersec
                read_iops = [double]$_.DiskReadsPersec; write_iops = [double]$_.DiskWritesPersec
                util = Limit-Pct (100 - [double]$_.PercentIdleTime)
            }
        })

    $raw = @{}
    foreach ($r in (Try-Cim 'Win32_PerfRawData_Tcpip_NetworkInterface')) { $raw[$r.Name] = $r }
    $rxRate = 0.0; $txRate = 0.0
    $s.interfaces = @(Try-Cim 'Win32_PerfFormattedData_Tcpip_NetworkInterface' | Where-Object { $_.Name -notmatch 'isatap|Loopback|Teredo' } | Select-Object -First 64 | ForEach-Object {
            $r = $raw[$_.Name]
            $rxRate += [double]$_.BytesReceivedPersec; $txRate += [double]$_.BytesSentPersec
            [ordered]@{
                name = ([string]$_.Name).Substring(0, [math]::Min(64, ([string]$_.Name).Length)); up = $true
                rx_bytes = if ($r) { [long]$r.BytesReceivedPersec } else { 0 }; tx_bytes = if ($r) { [long]$r.BytesSentPersec } else { 0 }
                rx_rate = [double]$_.BytesReceivedPersec; tx_rate = [double]$_.BytesSentPersec
                rx_errors = [long]$_.PacketsReceivedErrors; tx_errors = [long]$_.PacketsOutboundErrors
                rx_drops = [long]$_.PacketsReceivedDiscarded; tx_drops = [long]$_.PacketsOutboundDiscarded
            }
        })
    $s.net_rx_rate = $rxRate; $s.net_tx_rate = $txRate

    try {
        $map = @{ Established = 'established'; Listen = 'listen'; TimeWait = 'time_wait'; CloseWait = 'close_wait'; SynSent = 'syn_sent'; SynReceived = 'syn_recv' }
        $tcp = [ordered]@{ established = 0; listen = 0; time_wait = 0; close_wait = 0; syn_sent = 0; syn_recv = 0 }
        foreach ($g in (Get-NetTCPConnection -ErrorAction Stop | Group-Object -Property State)) {
            $k = $map[[string]$g.Name]; if ($k) { $tcp[$k] = $g.Count }
        }
        $s.tcp = $tcp
    } catch { }

    if ($WithProcesses) {
        $p = Get-Processes ([math]::Max(1, $s.cores.Count))
        $s.processes = $p.items
        if (-not $s.procs_total) { $s.procs_total = $p.total }
    }
    return $s
}

# ---------------------------------------------------------------- Windows services, IIS, SQL Server
# Auto-start services that normally stop on their own after doing their job.
$ServiceIgnore = @('gupdate', 'gupdatem', 'edgeupdate', 'edgeupdatem', 'MapsBroker', 'sppsvc', 'RemoteRegistry', 'tiledatamodelsvc', 'WbioSrvc',
    'BITS', 'CDPSvc', 'TrustedInstaller', 'wuauserv', 'UsoSvc', 'ShellHWDetection', 'clr_optimization_v4.0.30319_32', 'clr_optimization_v4.0.30319_64',
    'NetTcpPortSharing', 'sppuinotify', 'WaaSMedicSvc', 'Intel(R) TPM Provisioning Service', 'GoogleUpdaterService', 'GoogleUpdaterInternalService', 'OneSyncSvc')

function Get-ServiceSamples {
    $now = (Get-Date).ToUniversalTime().ToString('o')
    $out = New-Object System.Collections.Generic.List[object]
    $svcs = Try-Cim 'Win32_Service'
    $stopped = @($svcs | Where-Object { $_.StartMode -eq 'Auto' -and $_.State -ne 'Running' -and $ServiceIgnore -notcontains $_.Name -and $_.Name -notmatch '_[0-9a-f]{4,}$' })
    $names = (($stopped | Select-Object -First 15 | ForEach-Object { $_.Name }) -join ', ')
    $out.Add([ordered]@{ kind = 'windows_service'; name = 'auto-start services'; ts = $now; ok = ($stopped.Count -eq 0)
            error = if ($stopped.Count) { ("Stopped: " + $names).Substring(0, [math]::Min(500, ("Stopped: " + $names).Length)) } else { $null }
            data = [ordered]@{ auto_total = @($svcs | Where-Object { $_.StartMode -eq 'Auto' }).Count; stopped = $stopped.Count; running = @($svcs | Where-Object { $_.State -eq 'Running' }).Count }
        })

    $w3 = $svcs | Where-Object { $_.Name -eq 'W3SVC' } | Select-Object -First 1
    if ($w3) {
        $web = Try-Cim 'Win32_PerfFormattedData_W3SVC_WebService' | Where-Object { $_.Name -eq '_Total' } | Select-Object -First 1
        $data = [ordered]@{ state = [string]$w3.State }
        if ($web) {
            $data.current_connections = [long]$web.CurrentConnections; $data.requests_per_sec = [double]$web.TotalMethodRequestsPersec
            $data.bytes_sent_per_sec = [double]$web.BytesSentPersec; $data.not_found_errors_per_sec = [double]$web.NotFoundErrorsPersec
        }
        $asp = Try-Cim 'Win32_PerfFormattedData_ASPNET_ASPNETApplications' | Where-Object { $_.Name -eq '__Total__' } | Select-Object -First 1
        if ($asp) { $data.aspnet_requests_per_sec = [double]$asp.RequestsPerSec; $data.aspnet_errors_per_sec = [double]$asp.ErrorsTotalPerSec }
        $out.Add([ordered]@{ kind = 'iis'; name = 'W3SVC'; ts = $now; ok = ($w3.State -eq 'Running'); error = if ($w3.State -ne 'Running') { "W3SVC is $($w3.State)" } else { $null }; data = $data })
    }

    foreach ($sql in @($svcs | Where-Object { $_.Name -eq 'MSSQLSERVER' -or $_.Name -like 'MSSQL$*' } | Select-Object -First 8)) {
        $inst = if ($sql.Name -eq 'MSSQLSERVER') { 'MSSQLSERVER' } else { $sql.Name.Substring(6) }
        $prefix = if ($inst -eq 'MSSQLSERVER') { 'MSSQLSERVER_SQLServer' } else { "MSSQL$($inst)_MSSQL$($inst)" }
        $data = [ordered]@{ state = [string]$sql.State }
        $gen = Try-Cim "Win32_PerfFormattedData_$($prefix)GeneralStatistics" | Select-Object -First 1
        $st = Try-Cim "Win32_PerfFormattedData_$($prefix)SQLStatistics" | Select-Object -First 1
        $buf = Try-Cim "Win32_PerfFormattedData_$($prefix)BufferManager" | Select-Object -First 1
        $locks = Try-Cim "Win32_PerfFormattedData_$($prefix)Locks" | Where-Object { $_.Name -eq '_Total' } | Select-Object -First 1
        if ($gen) { $data.user_connections = [long]$gen.UserConnections; $data.processes_blocked = [long]$gen.Processesblocked }
        if ($st) { $data.batch_requests_per_sec = [double]$st.BatchRequestsPersec; $data.compilations_per_sec = [double]$st.SQLCompilationsPersec }
        if ($buf) { $data.page_life_expectancy = [long]$buf.Pagelifeexpectancy }
        if ($locks) { $data.deadlocks_per_sec = [double]$locks.NumberofDeadlocksPersec; $data.lock_waits_per_sec = [double]$locks.LockWaitsPersec }
        $out.Add([ordered]@{ kind = 'mssql'; name = $inst; ts = $now; ok = ($sql.State -eq 'Running'); error = if ($sql.State -ne 'Running') { "SQL Server $inst is $($sql.State)" } else { $null }; data = $data })
    }
    return $out.ToArray()
}

# ---------------------------------------------------------------- event logs
function Get-EventLines([datetime]$Since) {
    $byLog = @{}
    foreach ($log in @('System', 'Application')) {
        try {
            $ev = Get-WinEvent -FilterHashtable @{ LogName = $log; Level = 1, 2, 3; StartTime = $Since } -MaxEvents 300 -ErrorAction Stop
        } catch { continue }  # "No events were found" is an error too
        $byLog[$log] = @($ev | Sort-Object TimeCreated | ForEach-Object {
                $msg = $_.Message
                if (-not $msg) { $msg = "(no message text, event data: $(@($_.Properties | ForEach-Object { $_.Value }) -join ' | '))" }
                $msg = ($msg -replace '\s+', ' ').Trim()
                $line = "[$($_.ProviderName)] EventID $($_.Id): $msg"
                if ($line.Length -gt 4000) { $line = $line.Substring(0, 4000) }
                [ordered]@{ ts = $_.TimeCreated.ToUniversalTime().ToString('o'); level = @{ 1 = 'error'; 2 = 'error'; 3 = 'warn' }[[int]$_.Level]; message = $line }
            })
    }
    return $byLog
}

# ---------------------------------------------------------------- state
function Read-Json([string]$Path) { if (Test-Path $Path) { return Get-Content $Path -Raw -Encoding UTF8 | ConvertFrom-Json } return $null }
function Save-Json([string]$Path, $Obj) {
    $tmp = "$Path.tmp"
    Set-Content -Path $tmp -Value (ConvertTo-Json -InputObject $Obj -Depth 6) -Encoding UTF8
    Move-Item -Path $tmp -Destination $Path -Force
}

function Protect-Directory([string]$Dir) {
    # SYSTEM and Administrators only: agent.json holds the server credential.
    if (-not $IsWin) { return }
    try {
        $acl = New-Object System.Security.AccessControl.DirectorySecurity
        $acl.SetAccessRuleProtection($true, $false)
        foreach ($sid in @('S-1-5-18', 'S-1-5-32-544')) {
            $id = New-Object System.Security.Principal.SecurityIdentifier($sid)
            $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($id, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
        }
        Set-Acl -Path $Dir -AclObject $acl
    } catch { Write-AgentLog 'warn' "could not restrict $Dir permissions: $($_.Exception.Message)" }
}

# ---------------------------------------------------------------- commands
function Invoke-Enroll {
    if (-not $Url -or -not $Token) { throw '-Url and -Token are required' }
    if ($Url -notmatch '^https://' -and $Url -notmatch '^http://(localhost|127\.0\.0\.1)') { throw 'Url must use https://' }
    if (-not (Test-Path $Root)) { New-Item -ItemType Directory -Path $Root -Force | Out-Null }
    Protect-Directory $Root
    $ca = $null
    if ($CaFile) { $ca = Join-Path $Root 'ca.pem'; if ((Resolve-Path $CaFile).Path -ne $ca) { Copy-Item $CaFile $ca -Force } }
    Set-PinnedCa $ca
    $body = Get-HostInfo
    $body.token = $Token
    $r = Invoke-Cg 'POST' '/api/v1/agent/enroll' $body $Url $null
    $cfg = [ordered]@{ api_url = $Url.TrimEnd('/'); server_id = $r.server_id; credential = $r.credential; interval_seconds = $r.config.interval_seconds
        logs = -not $NoLogs; processes = -not $NoProcesses; ca_file = $ca }
    Save-Json $ConfigPath $cfg
    Write-Host "Enrolled as server $($r.server_id). Config written to $ConfigPath"
}

function Invoke-Run {
    $cfg = Read-Json $ConfigPath
    if (-not $cfg) { throw "Not enrolled: $ConfigPath is missing. Run install.ps1 first." }
    Set-PinnedCa $cfg.ca_file
    $base = $cfg.api_url; $cred = $cfg.credential
    $interval = [int]$cfg.interval_seconds; if ($interval -lt 10) { $interval = 30 }
    $logsOn = [bool]$cfg.logs
    $state = Read-Json $StatePath
    $eventSince = if ($state -and $state.event_since) { [datetime]::Parse($state.event_since).ToUniversalTime() } else { (Get-Date).ToUniversalTime().AddMinutes(-10) }
    $queue = New-Object System.Collections.Generic.List[object]
    $due = @{ sample = 0; svc = 0; logs = 0 }
    $fail = 0
    Write-AgentLog 'info' "agent $VERSION started, api $base, interval ${interval}s"
    [void](Get-Sample $false)  # prime the performance counters; the first formatted reading is often 0
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        $t = $clock.Elapsed.TotalSeconds
        try {
            if ($t -ge $due.sample) {
                $due.sample = $t + $interval
                $queue.Add((Get-Sample ([bool]$cfg.processes)))
                if ($queue.Count -gt 360) { $queue.RemoveRange(0, $queue.Count - 360) }  # keep ~3h at 30s while offline
                $hb = Get-HostInfo; $hb.queue_size = $queue.Count; $hb.docker_available = $false
                $r = Invoke-Cg 'POST' '/api/v1/agent/heartbeat' $hb $base $cred
                if ($r.config) {
                    if ($r.config.interval_seconds) { $interval = [int]$r.config.interval_seconds }
                    $logsOn = [bool]$cfg.logs -and [bool]$r.config.log_collection_enabled
                }
                while ($queue.Count -gt 0) {
                    $batch = $queue.GetRange(0, [math]::Min(100, $queue.Count)).ToArray()
                    [void](Invoke-Cg 'POST' '/api/v1/agent/metrics' @{ samples = $batch } $base $cred)
                    $queue.RemoveRange(0, $batch.Count)
                }
                $fail = 0
            }
            if ($t -ge $due.svc) {
                $due.svc = $t + [math]::Max(30, $interval)
                $svc = Get-ServiceSamples
                if ($svc.Count) { [void](Invoke-Cg 'POST' '/api/v1/agent/services' @{ services = $svc } $base $cred) }
            }
            if ($logsOn -and $t -ge $due.logs) {
                $due.logs = $t + 30
                $until = (Get-Date).ToUniversalTime()
                $byLog = Get-EventLines $eventSince.ToLocalTime()
                foreach ($k in $byLog.Keys) {
                    $lines = @($byLog[$k])
                    for ($i = 0; $i -lt $lines.Count; $i += 500) {
                        $chunk = $lines[$i..([math]::Min($lines.Count, $i + 500) - 1)]
                        [void](Invoke-Cg 'POST' '/api/v1/agent/logs/lines' @{ source = "eventlog:$k"; lines = @($chunk) } $base $cred)
                    }
                }
                $eventSince = $until
                Save-Json $StatePath @{ event_since = $eventSince.ToString('o') }
            }
        } catch {
            $status = $_.Exception.Data['status']
            $fail++
            Write-AgentLog 'warn' "cycle failed: $($_.Exception.Message)"
            if ($status -eq 401) { Write-AgentLog 'error' 'credential rejected (server revoked or deleted); stopping'; exit 3 }
            Start-Sleep -Seconds ([math]::Min(60, 2 * $fail))
        }
        Start-Sleep -Seconds 1
    }
}

switch ($Command) {
    'enroll' { Invoke-Enroll }
    'run' { Invoke-Run }
    'once' { Get-Sample (-not $NoProcesses) | ConvertTo-Json -Depth 6; Get-ServiceSamples | ConvertTo-Json -Depth 6 }
    'status' {
        $cfg = Read-Json $ConfigPath
        $task = $null; try { $task = Get-ScheduledTask -TaskName 'CloudGuard Agent' -ErrorAction Stop } catch { }
        [ordered]@{ version = $VERSION; enrolled = [bool]$cfg; api_url = $cfg.api_url; server_id = $cfg.server_id; task_state = if ($task) { [string]$task.State } else { 'not installed' }; log = $LogPath } | ConvertTo-Json
    }
}
