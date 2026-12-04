<#
CloudGuard agent installer for Windows. Run in an elevated (Administrator) PowerShell:

  & ([scriptblock]::Create((irm https://YOUR-CLOUDGUARD/api/v1/agent/install.ps1))) -Url https://YOUR-CLOUDGUARD -Token cge_...

Options: -CaFile C:\path\ca.pem (private/self-signed CA, pinned for the agent only)  -NoLogs  -NoProcesses  |  -Uninstall
The agent runs as a scheduled task "CloudGuard Agent" under the SYSTEM account, starts at boot and restarts on failure.
#>
[CmdletBinding()]
param(
    [string]$Url,
    [string]$Token,
    [string]$CaFile,
    [switch]$NoLogs,
    [switch]$NoProcesses,
    [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'
$TaskName = 'CloudGuard Agent'
$InstallDir = Join-Path $env:ProgramFiles 'CloudGuard'
$DataDir = Join-Path $env:ProgramData 'CloudGuard'
$AgentPath = Join-Path $InstallDir 'cloudguard-agent.ps1'

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run this in an elevated PowerShell (Run as Administrator).' }

if ($Uninstall) {
    try { Stop-ScheduledTask -TaskName $TaskName -ErrorAction Stop } catch { }
    try { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop } catch { }
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -like '*cloudguard-agent.ps1*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Remove-Item -Recurse -Force $InstallDir, $DataDir -ErrorAction SilentlyContinue
    Write-Host 'CloudGuard agent removed.'
    return
}

if (-not $Url -or -not $Token) { throw '-Url and -Token are required' }
if ($Url -notmatch '^https://' -and $Url -notmatch '^http://(localhost|127\.0\.0\.1)') { throw 'Url must use https://' }
if ($PSVersionTable.PSVersion.Major -lt 5) { throw 'Windows PowerShell 5.1 or newer is required' }
$Url = $Url.TrimEnd('/')

New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
$tmp = Join-Path $env:TEMP ('cloudguard-agent-' + [guid]::NewGuid().ToString('N') + '.ps1')
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
try {
    Invoke-WebRequest -UseBasicParsing -Uri "$Url/api/v1/agent/cloudguard-agent.ps1" -OutFile $tmp
} catch {
    $hint = if ($CaFile) { "Import-Certificate -FilePath '$CaFile' -CertStoreLocation Cert:\LocalMachine\Root" } else { 'pass -CaFile and import that CA' }
    throw "Could not download the agent over HTTPS ($($_.Exception.Message)). If the server uses a self-signed certificate: $hint, then run this again."
}
Move-Item $tmp $AgentPath -Force
# Scripts downloaded from the internet carry a zone mark; the task runs with -ExecutionPolicy Bypass anyway.
Unblock-File -Path $AgentPath -ErrorAction SilentlyContinue

if (Test-Path (Join-Path $DataDir 'agent.json')) {
    Write-Host "Existing enrollment found at $DataDir\agent.json; keeping it (run with -Uninstall first to re-enroll)."
} else {
    $enroll = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $AgentPath, 'enroll', '-Url', $Url, '-Token', $Token)
    if ($CaFile) { $enroll += @('-CaFile', (Resolve-Path $CaFile).Path) }
    if ($NoLogs) { $enroll += '-NoLogs' }
    if ($NoProcesses) { $enroll += '-NoProcesses' }
    & powershell.exe @enroll
    if ($LASTEXITCODE -ne 0) { throw 'Enrollment failed (see the message above).' }
}

try { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop } catch { }
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$AgentPath`" run"
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$taskPrincipal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $taskPrincipal -Description 'CloudGuard monitoring agent' | Out-Null
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 3
Write-Host "CloudGuard agent installed and running (task '$TaskName', SYSTEM)."
Write-Host "Status: powershell -ExecutionPolicy Bypass -File `"$AgentPath`" status    Log: $DataDir\agent.log"
