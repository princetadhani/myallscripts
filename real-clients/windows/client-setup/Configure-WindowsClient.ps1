# Invoked by setup_windows_client.py. Credentials arrive as one JSON line on SSH stdin.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-StrictMode -Version Latest
$c = [Console]::In.ReadLine() | ConvertFrom-Json
$script:pending = $false
$script:rebootRequired = $false
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'An elevated Administrator SSH session is required.'
}
$user = Get-LocalUser -Name $env:USERNAME
$userHive = "Registry::HKEY_USERS\$($user.SID.Value)"
# SSH may not load HKCU; mounting the actual user hive avoids changing SYSTEM's preferences.
$hiveLoaded = $false
if (-not (Test-Path $userHive)) {
    & reg.exe load "HKU\$($user.SID.Value)" "$env:USERPROFILE\NTUSER.DAT" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not load the SSH user registry hive' }
    $hiveLoaded = $true
}
function Pending([string]$message) {
    $script:pending = $true
    Write-Output "  [PENDING] $message"
}
function Step([string]$title, [scriptblock]$body) {
    Write-Output "`n$title"
    try { & $body; Write-Output '  [OK] Section completed' }
    catch { Pending $_.Exception.Message }
}
function Reg([string]$path, [string]$name, $value, [string]$type = 'DWord') {
    if (-not (Test-Path -LiteralPath $path)) { New-Item -Path $path -Force | Out-Null }
    $old = Get-ItemPropertyValue -LiteralPath $path -Name $name -ErrorAction SilentlyContinue
    if ($null -eq $old -or $old -cne $value) {
        New-ItemProperty -LiteralPath $path -Name $name -Value $value -PropertyType $type -Force | Out-Null
        Write-Output "  [UPDATED] $name"
    }
    if ((Get-ItemPropertyValue -LiteralPath $path -Name $name) -cne $value) { throw "Registry verification failed: $name" }
}
function Native([string]$exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "$exe failed (exit $LASTEXITCODE)" }
}
function Firewall([string]$name, [string]$protocol, [string]$port = '') {
    # Recreate only rules owned by this helper, with known scope/profile/action.
    Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    $parameters = @{Name=$name; DisplayName=$name; Direction='Inbound'; Action='Allow';
                    Enabled='True'; Profile='Any'; Protocol=$protocol}
    if ($port) { $parameters.LocalPort = $port }
    if ($protocol -eq 'ICMPv4') { $parameters.IcmpType = 8 }
    New-NetFirewallRule @parameters | Out-Null
    if ((Get-NetFirewallRule -Name $name).Enabled -ne 'True') { throw "Firewall rule verification failed: $name" }
}
function ProtectDirectory([string]$path) {
    New-Item -ItemType Directory -Path $path -Force | Out-Null
    # Protect credentials using SID-based ACLs on localized Windows too.
    Native 'icacls.exe' @($path, '/inheritance:r', '/grant:r',
        '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', "*$($user.SID.Value):(OI)(CI)F")
}
try {
    Step '3.1. SSH Setup (existing connection)' {
        Set-Service sshd -StartupType Automatic
        if ((Get-Service sshd).Status -ne 'Running') { throw 'sshd is not running' }
        Firewall 'WiFiLab-SSH' 'TCP' ([string]$c.sshPort)
        Write-Output '  Existing SSH connection verified; sshd configured for boot.'
    }
    Step '3.2. VNC Setup' {
        # TightVNC MSI properties configure both new and existing installations.
        $msi = Join-Path $PSScriptRoot 'tightvnc-2.8.85-gpl-setup-64bit.msi'
        # Password reaches msiexec only on the target; never print arguments or enable MSI logs.
        $arguments = '/i "{0}" /qn /norestart ADDLOCAL=Server SERVER_REGISTER_AS_SERVICE=1 SERVER_ADD_FIREWALL_EXCEPTION=1 SET_USEVNCAUTHENTICATION=1 VALUE_OF_USEVNCAUTHENTICATION=1 SET_PASSWORD=1 VALUE_OF_PASSWORD="{1}"' -f $msi, $c.vncPassword
        if (Get-Service tvnserver -ErrorAction SilentlyContinue) { $arguments += ' REINSTALL=ALL REINSTALLMODE=vomus' }
        $process = Start-Process msiexec.exe -ArgumentList $arguments -Wait -PassThru
        if ($process.ExitCode -notin @(0, 3010)) { throw "TightVNC MSI failed: $($process.ExitCode)" }
        if ($process.ExitCode -eq 3010) { $script:rebootRequired = $true }
        Set-Service tvnserver -StartupType Automatic
        Restart-Service tvnserver
        Firewall 'WiFiLab-VNC' 'TCP' '5900'
        if ((Get-Service tvnserver).Status -ne 'Running') { throw 'TightVNC service is not running' }
    }
    Step '3.3. Enable Automatic Admin Login' {
        Write-Output '  Auto-login stores a readable password in the Winlogon registry key.'
        $path = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
        Reg $path 'DefaultUserName' $user.Name 'String'
        Reg $path 'DefaultDomainName' $env:COMPUTERNAME 'String'
        Reg $path 'DefaultPassword' $c.password 'String'
        Reg $path 'AutoAdminLogon' '1' 'String'
        Remove-ItemProperty $path 'AutoLogonCount' -ErrorAction SilentlyContinue
        $account = if ($c.localAccount) { $c.localAccount } else { $user.Name }
        Set-LocalUser -Name $account -PasswordNeverExpires $true
        if ($null -ne (Get-LocalUser -Name $account).PasswordExpires) {
            throw 'Password expiry policy verification failed'
        }
    }
    Step '3.4. Enable ICMP (Ping)' { Firewall 'WiFiLab-ICMPv4' 'ICMPv4' }
    Step '3.5. Automatic Recovery from BSOD' {
        $path = 'HKLM:\SYSTEM\CurrentControlSet\Control\CrashControl'
        Reg $path 'AutoReboot' 1
        Reg $path 'CrashDumpEnabled' 7
        Write-Output '  Automatic restart and automatic memory dump configured; no crash test is performed.'
    }
    Step '3.6. Enable Remote Desktop Protocol (RDP)' {
        $edition = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').EditionID
        if ($edition -match '^Core') { throw 'Windows Home does not support the RDP server; use VNC or upgrade Windows' }
        Reg 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server' 'fDenyTSConnections' 0
        Set-Service TermService -StartupType Automatic
        Start-Service TermService
        Firewall 'WiFiLab-RDP-TCP' 'TCP' '3389'
        Firewall 'WiFiLab-RDP-UDP' 'UDP' '3389'
        if ((Get-Service TermService).Status -ne 'Running') { throw 'RDP service is not running' }
    }
    Step '3.7. Enable Location Services' {
        Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\LocationAndSensors' 'DisableLocation' 0
        Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\LocationAndSensors' 'DisableWindowsLocationProvider' 0
        foreach ($root in @('HKLM:\SOFTWARE', "$userHive\Software")) {
            Reg "$root\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\location" 'Value' 'Allow' 'String'
            Reg "$root\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\location\NonPackaged" 'Value' 'Allow' 'String'
        }
        Set-Service lfsvc -StartupType Manual
        Start-Service lfsvc
        Write-Output '  Location settings applied; verify Wi-Fi scan/location access in the interactive user session.'
    }
    Step '3.8. Power Settings Configuration' {
        Reg "$userHive\Software\Microsoft\Windows NT\CurrentVersion\Winlogon" 'EnableGoodbye' 0
        Reg "$userHive\Control Panel\Desktop" 'ScreenSaverIsSecure' '0' 'String'
        Reg "$userHive\Control Panel\Desktop" 'ScreenSaveActive' '0' 'String'
        Reg "$userHive\Control Panel\Desktop" 'DelayLockInterval' ([uint32]::MaxValue)
        foreach ($source in @('ac', 'dc')) {
            Native 'powercfg.exe' @('/change', "monitor-timeout-$source", '3')
            Native 'powercfg.exe' @('/change', "standby-timeout-$source", '0')
            Native 'powercfg.exe' @('/change', "hibernate-timeout-$source", '0')
            Native 'powercfg.exe' @("/set${source}valueindex", 'SCHEME_CURRENT', 'SUB_NONE', 'CONSOLELOCK', '0')
        }
        Native 'powercfg.exe' @('/hibernate', 'off')
        Native 'powercfg.exe' @('/setactive', 'SCHEME_CURRENT')
 try {
  # Windows 11 APIs use GUID pointers (ref/out), including on ARM64.
  # Set each configured source separately; the effective mode may be overridden
  # by Windows policy or other system signals.
  Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class LabConfiguredPowerModes {
 [DllImport("powrprof.dll", ExactSpelling=true)] public static extern uint PowerGetUserConfiguredACPowerMode(out Guid mode);
 [DllImport("powrprof.dll", ExactSpelling=true)] public static extern uint PowerGetUserConfiguredDCPowerMode(out Guid mode);
 [DllImport("powrprof.dll", ExactSpelling=true)] public static extern uint PowerSetUserConfiguredACPowerMode(ref Guid mode);
 [DllImport("powrprof.dll", ExactSpelling=true)] public static extern uint PowerSetUserConfiguredDCPowerMode(ref Guid mode);
}
'@
  $efficiency=[Guid]'961cc777-2547-4f9d-8174-7d86181b8a7a'
  foreach($source in @('ac','dc')) {
   try {
    $label=if($source -eq 'ac') { 'plugged in' } else { 'on battery' }
    $current=[Guid]::Empty
    if($source -eq 'ac') { $code=[LabConfiguredPowerModes]::PowerGetUserConfiguredACPowerMode([ref]$current) }
    else { $code=[LabConfiguredPowerModes]::PowerGetUserConfiguredDCPowerMode([ref]$current) }
    if($code -ne 0) { throw "Cannot read $label power mode (Windows error $code)." }
    if($current -ne $efficiency) {
     if($source -eq 'ac') { $code=[LabConfiguredPowerModes]::PowerSetUserConfiguredACPowerMode([ref]$efficiency) }
     else { $code=[LabConfiguredPowerModes]::PowerSetUserConfiguredDCPowerMode([ref]$efficiency) }
     if($code -ne 0) { throw "Cannot set $label power mode (Windows error $code)." }
     Write-Output "  [UPDATED] Power mode ($label): Best power efficiency."
    }
    if($source -eq 'ac') { $code=[LabConfiguredPowerModes]::PowerGetUserConfiguredACPowerMode([ref]$current) }
    else { $code=[LabConfiguredPowerModes]::PowerGetUserConfiguredDCPowerMode([ref]$current) }
    if($code -ne 0 -or $current -ne $efficiency) { throw "Power mode readback failed ($label)." }
    Write-Output "  [OK] Configured power mode ($label): Best power efficiency (verified)."
   } catch {
    $script:pending=$true
    Write-Output ('  [PENDING] Power mode ('+$source+'): '+$_.Exception.Message+' Select Best power efficiency in Settings > System > Power & battery > Power mode if needed.')
   }
  }
 } catch {
  $script:pending=$true
  Write-Output ('  [PENDING] '+$_.Exception.Message+' Select Best power efficiency for plugged in and battery in Settings > System > Power & battery > Power mode.')
 }
        Write-Output '  Display 3 minutes; sleep/hibernate off; Dynamic Lock off; wake sign-in disabled.'
    }
    Step '3.9. UI Cleanup & App Removal' {
        Reg "$userHive\Software\Microsoft\Windows\CurrentVersion\Search" 'SearchboxTaskbarMode' 0
        Reg "$userHive\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced" 'TaskbarDa' 0
        Reg "$userHive\Software\Microsoft\Windows\CurrentVersion\Feeds" 'ShellFeedsTaskbarViewMode' 2
        if ($c.removeApps) {
            # Explicit product allowlist. Do not remove unrelated desktop files or startup entries.
            Get-AppxPackage -User $user.SID.Value | Where-Object {
                $_.Name -in @('MSTeams', 'MicrosoftTeams', 'Microsoft.XboxApp', 'Microsoft.GamingApp',
                    'Microsoft.XboxGamingOverlay', 'Microsoft.XboxGameOverlay', 'Microsoft.XboxIdentityProvider',
                    'Microsoft.XboxSpeechToTextOverlay', 'Microsoft.Xbox.TCUI')
            } | ForEach-Object { Remove-AppxPackage -Package $_.PackageFullName -User $user.SID.Value }
            $oneDrive = @("$env:SystemRoot\SysWOW64\OneDriveSetup.exe", "$env:SystemRoot\System32\OneDriveSetup.exe") |
                Where-Object { Test-Path $_ } | Select-Object -First 1
            if ($oneDrive) {
                $p = Start-Process $oneDrive -ArgumentList '/uninstall' -Wait -PassThru
                if ($p.ExitCode -ne 0) { throw "OneDrive uninstall failed: $($p.ExitCode)" }
            }
        } else { Pending 'App removal not selected. Review Teams, Xbox, OneDrive and unnecessary Startup apps; use --remove-lab-apps for the listed products.' }
        Write-Output '  Taskbar changes take effect at next login. Review unused desktop icons/startup apps manually.'
    }
    Step '3.9.1. Uninstall Dell Optimizer Core' {
        $apps = @(Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
            'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue |
            Where-Object { $_.PSObject.Properties['DisplayName'] -and $_.DisplayName -eq 'Dell Optimizer Core' })
        foreach ($app in $apps) {
            if (-not $c.removeApps) { throw 'Dell Optimizer Core is installed; rerun with --remove-lab-apps before relying on dual-interface connectivity' }
            if ($app.PSChildName -notmatch '^\{[0-9A-Fa-f-]{36}\}$') { throw 'Dell Optimizer Core is not an MSI product; uninstall it using Installed Apps' }
            $p = Start-Process msiexec.exe -ArgumentList "/x $($app.PSChildName) /qn /norestart" -Wait -PassThru
            if ($p.ExitCode -notin @(0, 1605, 3010)) { throw "Dell uninstall failed: $($p.ExitCode)" }
            $script:rebootRequired = $true
        }
        Write-Output '  Dell Optimizer Core checked.'
    }
    Step '3.10. Force Wi-Fi to Stay Connected When Ethernet is Active' {
        Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WcmSvc\GroupPolicy' 'fMinimizeConnections' 0
    }
    Step '3.11. Prioritize Wi-Fi Interface Over Ethernet' {
        $adapters = @(Get-NetAdapter | Where-Object {
            if ($c.wifiAlias) { $_.Name -eq $c.wifiAlias }
            else { $_.NdisPhysicalMedium -eq 9 -or $_.InterfaceDescription -match 'Wi-?Fi|Wireless|802\.11' }
        })
        if ($adapters.Count -ne 1) { throw 'Cannot uniquely identify Wi-Fi adapter; provide --wifi-interface-alias' }
        foreach ($family in @('IPv4', 'IPv6')) {
            Set-NetIPInterface -InterfaceIndex $adapters[0].ifIndex -AddressFamily $family -AutomaticMetric Disabled -InterfaceMetric 5
            $interfaces = @(Get-NetIPInterface -InterfaceIndex $adapters[0].ifIndex -AddressFamily $family)
            if (@($interfaces | Where-Object { $_.InterfaceMetric -ne 5 }).Count) { throw 'Wi-Fi metric verification failed' }
        }
        Get-NetIPInterface | Format-Table InterfaceAlias, AddressFamily, AutomaticMetric, InterfaceMetric | Out-String | Write-Output
        Write-Output '  Route prefix length and competing routes still affect actual traffic routing.'
    }
    Step '3.12. Configure System Name' {
        if (-not $c.computerName) { throw 'Provide --computer-name with your rack/OS/Wi-Fi/IP naming convention (Windows limit: 15 characters)' }
        if ($env:COMPUTERNAME -ine $c.computerName) {
            Rename-Computer -NewName $c.computerName -Force
            # Auto-login must use the computer name that will be effective after reboot.
            Reg 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon' 'DefaultDomainName' $c.computerName 'String'
            $script:rebootRequired = $true
        }
    }
    Step '3.13. Enable Auto Update' {
        Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU' 'NoAutoUpdate' 0
        Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU' 'AUOptions' 4
        Reg 'HKLM:\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings' 'IsContinuousInnovationOptedIn' 1
        Set-Service wuauserv -StartupType Manual
        Start-Service wuauserv
        $session = New-Object -ComObject Microsoft.Update.Session
        $result = $session.CreateUpdateSearcher().Search("IsInstalled=0 and IsHidden=0")
        Write-Output "  Update search succeeded: $($result.Updates.Count) available updates. Automatic updates enabled."
    }
    Step '3.14.1. WiFiAgent Installation' {
        $install = 'C:\wifiagent'
        ProtectDirectory $install
        $staging = Join-Path $PSScriptRoot 'agent-extracted'
        Expand-Archive -LiteralPath (Join-Path $PSScriptRoot 'wifiagent-5.4.0-windows.zip') -DestinationPath $staging -Force
        $source = Join-Path $staging 'wifiagent-5.4.0-windows'
        if (-not (Test-Path "$source\wifiagent.app\wifiagent.exe")) { throw 'WiFiAgent archive is missing its executable' }
        # Touch only known agent files/tasks. Preserve existing conf, certificates and logs.
        $task = Get-ScheduledTask -TaskName 'wifiagent_task' -TaskPath '\WiFiAgentInstaller\' -ErrorAction SilentlyContinue
        if ($task) { Stop-ScheduledTask -InputObject $task }
        Get-Process -Name wifiagent -ErrorAction SilentlyContinue | Where-Object {
            $_.Path -eq "$install\wifiagent.app\wifiagent.exe"
        } | Stop-Process -Force
        New-Item -ItemType Directory -Path "$install\wifiagent.app", "$install\conf", "$install\logs" -Force | Out-Null
        Copy-Item "$source\wifiagent.app\wifiagent.exe" "$install\wifiagent.app\wifiagent.exe" -Force
        Copy-Item "$source\launcher.ps1" "$install\launcher.ps1" -Force
        if ((Get-FileHash "$source\wifiagent.app\wifiagent.exe").Hash -ne (Get-FileHash "$install\wifiagent.app\wifiagent.exe").Hash) { throw 'WiFiAgent executable hash mismatch' }
        $configPath = "$install\conf\config.yaml"
        if (Test-Path $configPath) {
            # Existing files can contain credentials; inherited restricted ACL protects backups too.
            Copy-Item $configPath ($configPath + '.backup-' + (Get-Date -Format 'yyyyMMddHHmmss'))
        }
        # JSON string scalars are valid YAML and safely quote passwords, colons and backslashes.
        $adminName = ConvertTo-Json -InputObject $user.Name -Compress
        $adminPassword = ConvertTo-Json -InputObject $c.password -Compress
        $manifest = ConvertTo-Json -InputObject ([string]$c.manifest) -Compress
        $yaml = @"
logs:
  inlogs: C:/wifiagent/logs/
  maxsize: 1
  maxbackups: 20
  maxage: 30
serverconfig:
  - name: http
    enable: 1
    port: 8083
    sslcert: na
    sslkey: na
  - name: https
    enable: 2
    port: 8084
    sslcert: C:/wifiagent/conf/server.crt
    sslkey: C:/wifiagent/conf/server.key
conf:
  path: C:/wifiagent/conf/
device:
  adminuser: $adminName
  adminpass: $adminPassword
flags:
  skipplaywright: false
upgrade:
  url: $manifest
  insecure: false
"@
        [IO.File]::WriteAllText($configPath, $yaml, (New-Object Text.UTF8Encoding($false)))
        Native 'icacls.exe' @($configPath, '/reset')
        Firewall 'WiFiLab-Agent' 'TCP' '8083'
        $script:agentInstalled = $true
    }
    Step '3.14.2. WiFiAgent Task Scheduler' {
        if (-not (Get-Variable agentInstalled -Scope Script -ErrorAction SilentlyContinue)) { throw 'Agent installation failed; task not changed' }
        # Register-ScheduledTask requires its Task Scheduler folder to exist.
        $scheduler = New-Object -ComObject Schedule.Service
        $scheduler.Connect()
        $root = $scheduler.GetFolder('\')
        try { $folder = $scheduler.GetFolder('\WiFiAgentInstaller') }
        catch { $folder = $root.CreateFolder('WiFiAgentInstaller') }
        $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\wifiagent\launcher.ps1'
        $repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
        $logon = New-ScheduledTaskTrigger -AtLogOn -User $user.Name
        $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 4) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
        # Password logon runs even before an interactive desktop is opened.
        Register-ScheduledTask -TaskName 'wifiagent_task' -TaskPath '\WiFiAgentInstaller\' -Action $action -Trigger @($repeat, $logon) -Settings $settings -User $user.SID.Value -Password $c.password -RunLevel Highest -Force | Out-Null
        $task = Get-ScheduledTask -TaskName 'wifiagent_task' -TaskPath '\WiFiAgentInstaller\'
        if ($task.Principal.RunLevel -ne 'Highest') { throw 'Agent task is not elevated' }
        Start-ScheduledTask -InputObject $task
    }
    Step '3.14.3. Schedule a Restart & Run WiFiAgent' {
        $action = New-ScheduledTaskAction -Execute 'shutdown.exe' -Argument '/r /f /t 60'
        $trigger = New-ScheduledTaskTrigger -Daily -At ([DateTime]::ParseExact($c.rebootAt, 'HH:mm', [Globalization.CultureInfo]::InvariantCulture))
        $principal = New-ScheduledTaskPrincipal -UserId 'S-1-5-18' -LogonType ServiceAccount -RunLevel Highest
        Register-ScheduledTask -TaskName 'DailyForceReboot' -Action $action -Trigger $trigger -Principal $principal -Force | Out-Null
        Get-ScheduledTask -TaskName 'DailyForceReboot' | Get-ScheduledTaskInfo | Format-List NextRunTime | Out-String | Write-Output
        Write-Output '  Daily forced reboot configured in client local time; no immediate reboot requested.'
    }
    Step '3.15. Verification' {
        $running = $false
        for ($i = 0; $i -lt 15; $i++) {
            $agent = @(Get-Process -Name wifiagent -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq 'C:\wifiagent\wifiagent.app\wifiagent.exe' })
            if ($agent.Count -gt 0) { $running = $true; break }
            Start-Sleep -Seconds 2
        }
        if (-not $running) { Pending 'WiFiAgent process not detected. Review C:\wifiagent\logs\launcher.log and the scheduled task result.' }
        foreach ($port in @(5900, 3389, 8083)) {
            if (-not (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)) { Pending "TCP $port is not listening" }
            else { Write-Output "  [OK] TCP $port listening locally" }
        }
        Write-Output '  Verify from controller: ping, SSH, VNC desktop/control, RDP, and an assigned WiFiAgent traffic profile.'
        Write-Output '  After the scheduled reboot: verify automatic login, both NICs, SSH and agent recovery.'
        Write-Output '  These desktop/reboot/traffic checks require observation and are not marked as verified.'
    }
    Write-Output "`n3.16. Troubleshooting"
    Write-Output '  SSH: sshd/IP/firewall. RDP: Windows edition/TermService. Agent: task history and C:\wifiagent\logs.'
    Write-Output '  Group Policy/MDM can override settings. Check Location privacy and sign-in UI after login.'
    Write-Output "  Restart required by installer/name changes: $script:rebootRequired. Registry changes may also need a restart."
} finally {
    $c.password = $null
    $c.vncPassword = $null
    if ($hiveLoaded) {
        [GC]::Collect(); [GC]::WaitForPendingFinalizers()
        & reg.exe unload "HKU\$($user.SID.Value)" | Out-Null
        if ($LASTEXITCODE -ne 0) { Pending 'Could not unload temporary user registry hive' }
    }
    # Expanded files contain no credentials and are only within this invocation's staging directory.
    $staging = Join-Path $PSScriptRoot 'agent-extracted'
    if (Test-Path $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
}
if ($script:pending) { exit 2 }
exit 0
