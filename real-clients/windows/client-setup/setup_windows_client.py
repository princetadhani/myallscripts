#!/usr/bin/env python3
"""Configure Windows lab client VNC, automatic admin login, and ICMP over SSH."""
from __future__ import annotations

import argparse
import builtins
import codecs
import os
import xml.etree.ElementTree as ET
import base64
import errno
import getpass
import hashlib
import io
import json
import logging
from pathlib import Path
import posixpath
import re
import socket
import subprocess
import sys
import time
import uuid

try:
    import paramiko
except ImportError:
    sys.exit("Install the SSH dependency: python3 -m pip install paramiko")

# Editable lab credentials, matching setup_mac_client.py's configuration style.
# Leave SSH_PASSWORD blank to receive a hidden prompt.
SSH_USERNAME = "pune-lab"
SSH_PASSWORD = "Arista1234"
# Section 3.2 of the Windows guide specifies this VNC password.
VNC_PASSWORD = "welcome"
# None reuses the SSH account/password, matching the Mac helper.
AUTO_LOGIN_USERNAME = None
AUTO_LOGIN_PASSWORD = None
SSH_PORT = 22
SSH_CONNECT_TIMEOUT = 15
SSH_BANNER_TIMEOUT = 60
SSH_AUTH_TIMEOUT = 30
VNC_SETUP_TIMEOUT = 600
TIGHTVNC_INSTALLER = Path(__file__).resolve().parent / "tightvnc-2.8.85-gpl-setup-64bit.msi"
WIFIAGENT_ARCHIVE = Path(__file__).resolve().parent / "wifiagent-5.5.0-windows.zip"
UPGRADE_MANIFEST_URL = "https://pune-abz-tftp.dt1.wifi.arista.cloud/tftp/misc/wifiagent/manifest.json"

PREFLIGHT_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:OS -ne 'Windows_NT') { throw 'Target is not Windows.' }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'The SSH account needs an elevated local Administrator session; UAC prompts cannot be answered over SSH.'
}
if (-not [Environment]::Is64BitOperatingSystem) { throw 'The bundled TightVNC MSI requires 64-bit Windows.' }
Write-Output ('  [OK] Windows: ' + [Environment]::OSVersion.VersionString)
Write-Output '  [OK] Administrator access verified.'
'''

r'''
The high-level flow is:
1. Connect through SSH and verify Windows administrator access.
2. Ask whether to configure TightVNC.
3. Copy the local MSI using SFTP over SSH into:C:\Users\Pune-Lab\.windows-vnc-setup-<unique-id>\
4. Verify the uploaded MSI’s SHA256 checksum.
5. Save a verified copy in Downloads.
6. Install TightVNC Server from that copy, setting password authentication to VNC_PASSWORD—currently welcome.
7. Configure its service to start automatically, then restart it.
8. Allow inbound TCP 5900 through Windows Firewall.
9. Check VNC connectivity from your controller.
10. Delete the temporary upload folder, keeping the Downloads MSI.
'''
VNC_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-StrictMode -Version Latest
$c = [Console]::In.ReadLine() | ConvertFrom-Json
try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'An elevated Administrator SSH session is required.'
    }
    if (-not (Test-Path -LiteralPath $c.installer)) { throw 'Uploaded TightVNC MSI not found.' }
    if ((Get-FileHash -LiteralPath $c.installer -Algorithm SHA256).Hash -ine $c.sha256) {
        throw 'Uploaded TightVNC MSI checksum does not match the local file.'
    }
    Write-Output '  [OK] Uploaded installer SHA256 verified.'
    # Resolve the account's Downloads known folder, including redirected locations.
    $folders = Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders' -ErrorAction SilentlyContinue
    $downloadsValue = if ($folders) { $folders.PSObject.Properties['{374DE290-123F-4565-9164-39C4925E467B}'] } else { $null }
    $downloads = if ($downloadsValue -and $downloadsValue.Value) {
        [Environment]::ExpandEnvironmentVariables([string]$downloadsValue.Value)
    } else { Join-Path $env:USERPROFILE 'Downloads' }
    New-Item -ItemType Directory -Path $downloads -Force | Out-Null
    $retainedInstaller = Join-Path $downloads 'tightvnc-2.8.85-gpl-setup-64bit.msi'
    Copy-Item -LiteralPath $c.installer -Destination $retainedInstaller -Force
    if ((Get-FileHash -LiteralPath $retainedInstaller -Algorithm SHA256).Hash -ine $c.sha256) {
        throw 'Downloads copy checksum verification failed.'
    }
    $c.installer = $retainedInstaller
    Write-Output ('  [OK] Installer saved permanently: ' + $retainedInstaller)
    $existing = Get-Service -Name tvnserver -ErrorAction SilentlyContinue
    # The MSI repair can rewrite capture preferences. Preserve the existing
    # mirror-driver setting (including its absence); only disable D3D capture.
    $serverKey = 'HKLM:\SOFTWARE\TightVNC\Server'
    $preserveMirror = Test-Path -LiteralPath $serverKey
    $mirrorPresent = $false
    $mirrorValue = $null
    $mirrorKind = $null
    if ($preserveMirror) {
        $registry = Get-Item -LiteralPath $serverKey
        $mirrorPresent = $registry.GetValueNames() -contains 'UseMirrorDriver'
        if ($mirrorPresent) {
            $mirrorValue = $registry.GetValue('UseMirrorDriver')
            $mirrorKind = $registry.GetValueKind('UseMirrorDriver')
        }
    }
    if ($existing) { Write-Output '  Reapplying TightVNC service/password settings to the existing installation...' }
    else { Write-Output '  Installing TightVNC Server as a Windows service...' }
    # MSI properties are documented by TightVNC. Install the server component only.
    # The VNC password arrives over SSH stdin; it is used in the local MSI command,
    # never in the SSH command, uploaded script, or console output. Do not enable MSI logs.
    # Escape trailing backslashes before the closing Windows command-line quote.
    $msiPassword = [regex]::Replace([string]$c.password, '(\\+)$', '$1$1')
    $arguments = '/i "{0}" /qn /norestart ADDLOCAL=Server SERVER_REGISTER_AS_SERVICE=1 SERVER_ADD_FIREWALL_EXCEPTION=1 SET_USEVNCAUTHENTICATION=1 VALUE_OF_USEVNCAUTHENTICATION=1 SET_PASSWORD=1 VALUE_OF_PASSWORD="{1}" SET_RFBPORT=1 VALUE_OF_RFBPORT=5900' -f $c.installer, $msiPassword
    if ($existing) { $arguments += ' REINSTALL=ALL REINSTALLMODE=vomus' }
    $process = Start-Process -FilePath msiexec.exe -ArgumentList $arguments -Wait -PassThru
    if ($process.ExitCode -notin @(0, 3010)) { throw "TightVNC installation failed (MSI exit code $($process.ExitCode))." }
    if ($process.ExitCode -eq 3010) { Write-Output '  [INFO] MSI requested a restart; no reboot will be performed by this script.' }
    $registry = Get-Item -LiteralPath $serverKey
    if ($preserveMirror) {
        if ($mirrorPresent) {
            if ($registry.GetValue('UseMirrorDriver') -ne $mirrorValue -or
                $registry.GetValueKind('UseMirrorDriver') -ne $mirrorKind) {
                $registry.SetValue('UseMirrorDriver', $mirrorValue, $mirrorKind)
            }
        } else {
            $registry.DeleteValue('UseMirrorDriver', $false)
        }
    }
    New-ItemProperty -LiteralPath $serverKey -Name UseD3D -Value 0 -PropertyType DWord -Force | Out-Null
    Set-Service -Name tvnserver -StartupType Automatic
    Restart-Service -Name tvnserver
    if ((Get-Service -Name tvnserver).Status -ne 'Running') { throw 'TightVNC Server service is not running.' }
    $registry = Get-Item -LiteralPath $serverKey
    if ($registry.GetValue('UseD3D') -ne 0 -or
        $registry.GetValueKind('UseD3D') -ne [Microsoft.Win32.RegistryValueKind]::DWord) {
        throw 'UseD3D was not verified as REG_DWORD 0 after restarting TightVNC.'
    }
    Write-Output '  [OK] Direct3D capture: Disabled (UseD3D = 0).'
    if ($preserveMirror) {
        if ($mirrorPresent) {
            if ($registry.GetValue('UseMirrorDriver') -ne $mirrorValue -or
                $registry.GetValueKind('UseMirrorDriver') -ne $mirrorKind) {
                throw 'The original UseMirrorDriver setting was not preserved.'
            }
            Write-Output ('  [OK] UseMirrorDriver: ' + $mirrorValue + ' (preserved).')
        } else {
            if ($registry.GetValueNames() -contains 'UseMirrorDriver') {
                throw 'UseMirrorDriver was originally absent but is now present.'
            }
            Write-Output '  [OK] UseMirrorDriver: Unconfigured (preserved).'
        }
    } else {
        Write-Output '  [INFO] Mirror driver: Fresh-install default retained.'
    }
    # Maintain only our own allow rule. Keep the existing firewall profile state.
    Get-NetFirewallRule -Name 'WiFiLab-TightVNC' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -Name 'WiFiLab-TightVNC' -DisplayName 'Wi-Fi Lab TightVNC (TCP 5900)' `
        -Direction Inbound -Protocol TCP -LocalPort 5900 -Action Allow -Enabled True -Profile Any | Out-Null
    Write-Output '  [OK] TightVNC service: Running; startup: Automatic.'
    Write-Output '  [OK] VNC password authentication configured; inbound TCP 5900 allowed.'
    exit 0
} catch {
    # Do not echo invocation lines/arguments that could contain the VNC password.
    [Console]::Error.WriteLine('  [ERROR] ' + $_.Exception.Message)
    exit 1
} finally {
    $c.password = $null
    $arguments = $null
    $msiPassword = $null
}
'''


AUTO_LOGIN_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-StrictMode -Version Latest
$c = [Console]::In.ReadLine() | ConvertFrom-Json
try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'An elevated Administrator SSH session is required.'
    }
    $user = Get-LocalUser -Name $c.username -ErrorAction Stop
    if (-not $user.Enabled) { throw 'The automatic-login account is disabled.' }
    $admins = @(Get-LocalGroupMember -SID 'S-1-5-32-544')
    if ($user.SID.Value -notin @($admins | ForEach-Object { $_.SID.Value })) {
        throw 'The automatic-login account must be a direct member of local Administrators.'
    }
    $policy = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System'
    foreach ($name in @('legalnoticecaption', 'legalnoticetext')) {
        $property = $policy.PSObject.Properties[$name]
        if ($property -and -not [string]::IsNullOrWhiteSpace(([string]$property.Value).Trim([char]0))) {
            Write-Output '  [PENDING] A logon notice is configured and may block automatic login. No login settings changed.'
            exit 2
        }
    }
    # Validate the local account password without logging it or writing a credential file.
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class LabAutoLoginNative {
 [DllImport("advapi32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
 [return: MarshalAs(UnmanagedType.Bool)]
 public static extern bool LogonUser(string user, string domain, string password, int type, int provider, out IntPtr token);
 [DllImport("kernel32.dll")]
 [return: MarshalAs(UnmanagedType.Bool)]
 public static extern bool CloseHandle(IntPtr token);
}
'@
    $token = [IntPtr]::Zero
    try {
        if (-not [LabAutoLoginNative]::LogonUser($user.Name, $env:COMPUTERNAME, $c.password, 2, 0, [ref]$token)) {
            $code = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
            throw "Local interactive credential validation failed (Windows error $code). No login settings changed."
        }
    } finally {
        if ($token -ne [IntPtr]::Zero) { [void][LabAutoLoginNative]::CloseHandle($token) }
    }
    Write-Output '  [OK] Local administrator credentials validated.'
    $key = [Microsoft.Win32.Registry]::LocalMachine.OpenSubKey('SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon', $true)
    if ($null -eq $key) { throw 'Winlogon registry key could not be opened for writing.' }
    try {
        $expected = [ordered]@{
            DefaultUserName = $user.Name
            DefaultDomainName = (Get-ItemPropertyValue 'HKLM:\SYSTEM\CurrentControlSet\Control\ComputerName\ComputerName' -Name ComputerName)
            DefaultPassword = [string]$c.password
            AutoAdminLogon = '1'
        }
        $changed = $false
        foreach ($name in $expected.Keys) {
            $exists = $name -in $key.GetValueNames()
            if (-not $exists -or $key.GetValue($name) -cne $expected[$name] -or
                $key.GetValueKind($name) -ne [Microsoft.Win32.RegistryValueKind]::String) {
                $key.SetValue($name, $expected[$name], [Microsoft.Win32.RegistryValueKind]::String)
                Write-Output "  [UPDATED] Winlogon: $name"
                $changed = $true
            }
        }
        # A leftover login-count limit would turn automatic login off after N boots.
        if ('AutoLogonCount' -in $key.GetValueNames()) {
            $key.DeleteValue('AutoLogonCount')
            Write-Output '  [UPDATED] Removed existing AutoLogonCount limit.'
            $changed = $true
        }
        foreach ($name in $expected.Keys) {
            if ($key.GetValue($name) -cne $expected[$name] -or
                $key.GetValueKind($name) -ne [Microsoft.Win32.RegistryValueKind]::String) {
                throw "Winlogon verification failed: $name"
            }
        }
        if (-not $changed) { Write-Output '  [OK] Automatic login already matches; no registry changes needed.' }
        Write-Output ('  [OK] Automatic admin login configured and verified for ' + $expected.DefaultDomainName + '\' + $user.Name)
        Write-Output '  [INFO] Actual automatic sign-in must be checked after your next planned reboot; no reboot performed.'
    } finally { $key.Close() }
    exit 0
} catch {
    [Console]::Error.WriteLine('  [ERROR] ' + $_.Exception.Message)
    exit 1
} finally {
    $c.password = $null
    if (Get-Variable expected -ErrorAction SilentlyContinue) { $expected['DefaultPassword'] = $null }
}
'''


ICMP_SCRIPT = r'''
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
 $p=New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
 if(-not $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Elevated Administrator required.' }
 $enabled=@(Get-NetFirewallProfile | Where-Object Enabled -ne 'False')
 if($enabled.Count) {
  Set-NetFirewallProfile -Profile Domain,Private,Public -Enabled False
  Write-Output '  [UPDATED] Windows Defender Firewall disabled: Domain, Private, Public.'
 } else { Write-Output '  [OK] All firewall profiles already disabled; no profile changes needed.' }
 $settings=@{Enabled='True';Direction='Inbound';Action='Allow';Profile='Any';Protocol='ICMPv4';IcmpType=8;Program='Any';Service='Any';LocalAddress='Any';RemoteAddress='Any'}
 function Matches($r) {
  if(-not $r) { return $false }
  $port=$r | Get-NetFirewallPortFilter
  $address=$r | Get-NetFirewallAddressFilter
  $app=$r | Get-NetFirewallApplicationFilter
  $service=$r | Get-NetFirewallServiceFilter
  return ($r.Enabled -eq 'True' -and $r.Direction -eq 'Inbound' -and $r.Action -eq 'Allow' -and
   $r.Profile -eq 'Any' -and $port.Protocol -in @('ICMPv4','1') -and
   [string]$port.IcmpType -in @('8','8:*','8:Any') -and $app.Program -eq 'Any' -and
   $service.Service -eq 'Any' -and [string]$address.LocalAddress -eq 'Any' -and [string]$address.RemoteAddress -eq 'Any')
 }
 $name='WiFiLab-ICMPv4'
 $rule=Get-NetFirewallRule -Name $name -PolicyStore PersistentStore -ErrorAction SilentlyContinue
 if(-not $rule) {
  New-NetFirewallRule -Name $name -DisplayName 'Allow ICMP Echo Request' @settings | Out-Null
  Write-Output '  [UPDATED] Created ICMPv4 Echo Request rule for all profiles/IPs.'
 } elseif(-not (Matches $rule)) {
  Set-NetFirewallRule -Name $name @settings | Out-Null
  Write-Output '  [UPDATED] Corrected existing ICMPv4 Echo Request rule.'
 } else { Write-Output '  [OK] ICMPv4 Echo Request rule already matches; no rule changes needed.' }
 $profiles=@(Get-NetFirewallProfile -PolicyStore ActiveStore)
 if($profiles.Count -ne 3 -or @($profiles | Where-Object Enabled -ne 'False').Count) { throw 'Effective firewall profiles are not all disabled; check Group Policy/MDM.' }
 if(-not (Matches (Get-NetFirewallRule -Name $name -PolicyStore ActiveStore))) { throw 'Effective ICMP rule verification failed; check Group Policy/MDM.' }
 Write-Output '  [OK] Verified: all firewall profiles disabled; inbound ICMPv4 Echo Request allowed.'
 exit 0
} catch { [Console]::Error.WriteLine('  [ERROR] '+$_.Exception.Message); exit 1 }
'''


BSOD_RECOVERY_SCRIPT = r'''
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
 $principal=New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
 if(-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Elevated Administrator required.' }
 $key=[Microsoft.Win32.Registry]::LocalMachine.OpenSubKey('SYSTEM\CurrentControlSet\Control\CrashControl',$true)
 if($null -eq $key) { throw 'CrashControl registry key could not be opened for writing.' }
 try {
  $expected=[ordered]@{AutoReboot=1;CrashDumpEnabled=7}
  foreach($name in $expected.Keys) {
   $exists=$name -in $key.GetValueNames()
   if(-not $exists -or $key.GetValueKind($name) -ne [Microsoft.Win32.RegistryValueKind]::DWord -or $key.GetValue($name) -ne $expected[$name]) {
    $key.SetValue($name,[int]$expected[$name],[Microsoft.Win32.RegistryValueKind]::DWord)
    Write-Output "  [UPDATED] CrashControl: $name=$($expected[$name]) (DWORD)"
   } else { Write-Output "  [OK] CrashControl: $name already matches; no change needed." }
  }
  foreach($name in $expected.Keys) {
   if($key.GetValueKind($name) -ne [Microsoft.Win32.RegistryValueKind]::DWord -or $key.GetValue($name) -ne $expected[$name]) { throw "CrashControl verification failed: $name" }
  }
 } finally { $key.Close() }
 Write-Output '  [OK] Verified: automatic restart enabled; Automatic memory dump selected.'
 Write-Output '  [INFO] No crash test or reboot performed.'
 exit 0
} catch { [Console]::Error.WriteLine('  [ERROR] '+$_.Exception.Message); exit 1 }
'''


RDP_SCRIPT = r'''
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
 $p=New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
 if(-not $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Elevated Administrator required.' }
 $edition=(Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').EditionID
 if($edition -match '^(Core|Starter|Cloud)') {
  Write-Output '  [PENDING] This Windows edition does not support the built-in RDP server. No RDP settings changed.'; exit 2
 }
 $policy=Get-ItemProperty 'HKLM:\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services' -Name fDenyTSConnections -ErrorAction SilentlyContinue
 if($policy -and $policy.fDenyTSConnections -eq 1) {
  Write-Output '  [PENDING] Group Policy disables RDP. Policy left unchanged.'; exit 2
 }
 $path='HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server'
 $current=Get-ItemPropertyValue $path -Name fDenyTSConnections
 if($current -ne 0) {
  New-ItemProperty $path -Name fDenyTSConnections -Value 0 -PropertyType DWord -Force | Out-Null
  Write-Output '  [UPDATED] Remote Desktop enabled.'
 } else { Write-Output '  [OK] Remote Desktop already enabled; no registry change needed.' }
 $service=Get-Service TermService
 if($service.StartType -eq 'Disabled') {
  Set-Service TermService -StartupType Manual
  Write-Output '  [UPDATED] TermService startup restored to Manual (Windows trigger-start service).'
 }
 if($service.Status -ne 'Running') { Start-Service TermService; Write-Output '  [UPDATED] Started TermService.' }
 # Enable Windows built-in RDP rules, without adding duplicate custom rules.
 foreach($name in @('RemoteDesktop-UserMode-In-TCP','RemoteDesktop-UserMode-In-UDP')) {
  $rule=Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
  if($rule -and $rule.Enabled -ne 'True') { $rule | Enable-NetFirewallRule; Write-Output "  [UPDATED] Enabled $name" }
 }
 $port=[int](Get-ItemPropertyValue ($path+'\WinStations\RDP-Tcp') -Name PortNumber)
 for($i=0;$i -lt 10;$i++) {
  $listener=Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
  if($listener) { break }; Start-Sleep -Seconds 1
 }
 if((Get-ItemPropertyValue $path -Name fDenyTSConnections) -ne 0 -or (Get-Service TermService).Status -ne 'Running' -or -not $listener) { throw 'RDP service/listener verification failed.' }
 Write-Output "  [OK] RDP service running; TCP listener verified."
 Write-Output "  [INFO] RDP port: $port"
 Write-Output '  [INFO] Existing Network Level Authentication, encryption, and account permissions retained.'
 exit 0
} catch { [Console]::Error.WriteLine('  [ERROR] '+$_.Exception.Message); exit 1 }
'''


POWER_SCRIPT = r'''
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
 $principal=New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
 if(-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Elevated Administrator required.' }
 $pending=$false
 function PowerDword($hive,$path,$name,[int]$value) {
  $key=$hive.CreateSubKey($path)
  try {
   if($name -notin $key.GetValueNames() -or $key.GetValueKind($name) -ne [Microsoft.Win32.RegistryValueKind]::DWord -or $key.GetValue($name) -ne $value) {
    $key.SetValue($name,$value,[Microsoft.Win32.RegistryValueKind]::DWord)
    Write-Output "  [UPDATED] $name"
   } else { Write-Output "  [OK] $name already matches." }
   if($key.GetValue($name) -ne $value -or $key.GetValueKind($name) -ne [Microsoft.Win32.RegistryValueKind]::DWord) { throw "Registry setting verification failed: $name" }
  } finally { $key.Close() }
 }
 function UserString($path,$name,[string]$value) {
  $key=[Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($path)
  try {
   if($name -notin $key.GetValueNames() -or $key.GetValueKind($name) -ne [Microsoft.Win32.RegistryValueKind]::String -or $key.GetValue($name) -cne $value) {
    $key.SetValue($name,$value,[Microsoft.Win32.RegistryValueKind]::String)
    Write-Output "  [UPDATED] $name ($path)"
   } else { Write-Output "  [OK] $name ($path) already matches." }
   if($key.GetValue($name) -cne $value -or $key.GetValueKind($name) -ne [Microsoft.Win32.RegistryValueKind]::String) { throw "User setting verification failed: $name" }
  } finally { $key.Close() }
 }
 PowerDword ([Microsoft.Win32.Registry]::CurrentUser) 'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon' 'EnableGoodbye' 0
 Write-Output '  [OK] Dynamic Lock → set to off'
 PowerDword ([Microsoft.Win32.Registry]::CurrentUser) 'Control Panel\Desktop' 'DelayLockInterval' -1
 # Zero disables the machine inactivity lock limit (seconds).
 PowerDword ([Microsoft.Win32.Registry]::LocalMachine) 'SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System' 'InactivityTimeoutSecs' 0
 Write-Output '  [OK] Machine inactivity lock limit → Disabled (registry verified)'
 # Screen saver settings are REG_SZ, including their local policy equivalents.
 foreach($path in @('Control Panel\Desktop','Software\Policies\Microsoft\Windows\Control Panel\Desktop')) {
  UserString $path 'ScreenSaveActive' '0'
  UserString $path 'ScreenSaverIsSecure' '0'
 }
 Write-Output '  [OK] Screen saver and screen saver password lock → Off for the SSH user (registry verified)'
 Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class LabPowerSettings {
 [DllImport("powrprof.dll")] public static extern uint PowerReadACValueIndex(IntPtr root, ref Guid scheme, ref Guid subgroup, ref Guid setting, out uint value);
 [DllImport("powrprof.dll")] public static extern uint PowerReadDCValueIndex(IntPtr root, ref Guid scheme, ref Guid subgroup, ref Guid setting, out uint value);
}
'@
 $active=& powercfg.exe /getactivescheme
 if($LASTEXITCODE -ne 0) { throw 'Cannot read active power scheme.' }
 $match=[regex]::Match(($active -join ' '),'[a-fA-F0-9]{8}(-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}')
 if(-not $match.Success) { throw 'No active power scheme GUID returned.' }
 $scheme=[Guid]$match.Value
 function ReadIndex($source,[Guid]$group,[Guid]$setting) {
  [uint32]$value=0
  if($source -eq 'ac') { $code=[LabPowerSettings]::PowerReadACValueIndex([IntPtr]::Zero,[ref]$scheme,[ref]$group,[ref]$setting,[ref]$value) }
  else { $code=[LabPowerSettings]::PowerReadDCValueIndex([IntPtr]::Zero,[ref]$scheme,[ref]$group,[ref]$setting,[ref]$value) }
  if($code -ne 0) { throw "Cannot read $source power setting ($code)." }
  return $value
 }
 $settings=@(
  @{Name='Display timeout';Group='7516b95f-f776-4464-8c53-06167f40cc99';Setting='3c0bc021-c8a8-4e07-a973-6b14cbcb2b7e';Value=180},
  @{Name='Sleep timeout';Group='238c9fa8-0aad-41ed-83f4-97be242c8f20';Setting='29f6c1db-86da-48c5-9fdb-f2b67b1f44da';Value=0},
  @{Name='Hibernate timeout';Group='238c9fa8-0aad-41ed-83f4-97be242c8f20';Setting='9d7815a6-7ee4-497e-8888-515a05f02364';Value=0},
  @{Name='Password on wake';Group='fea3413e-7e05-4911-9a71-700331f1c294';Setting='0e796bdb-100d-47d6-a2d5-f7d2daa51f51';Value=0},
  @{Name='Closing the lid';Group='4f971e89-eebd-4455-a8de-9e59040e7347';Setting='5ca83367-6e45-459f-a27b-476b1d01c936';Value=0}
 )
 $changed=$false
 foreach($item in $settings) {
  foreach($source in @('ac','dc')) {
   if((ReadIndex $source $item.Group $item.Setting) -ne $item.Value) {
    & powercfg.exe "/set${source}valueindex" $scheme $item.Group $item.Setting $item.Value
    if($LASTEXITCODE -ne 0) { throw "Cannot apply $($item.Name) ($source)." }
    $changed=$true
    Write-Output "  [UPDATED] $($item.Name) ($source)=$($item.Value)"
   } else { Write-Output "  [OK] $($item.Name) ($source) already matches." }
   if((ReadIndex $source $item.Group $item.Setting) -ne $item.Value) { throw "Power setting readback failed: $($item.Name) ($source)" }
  }
 }
 if($changed) { & powercfg.exe /setactive $scheme; if($LASTEXITCODE -ne 0) { throw 'Power scheme activation failed.' } }
 Write-Output '  [OK] Closing the lid (plugged in) → Do nothing'
 Write-Output '  [OK] Closing the lid (on battery) → Do nothing'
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
    $pending=$true
    Write-Output ('  [PENDING] Power mode ('+$source+'): '+$_.Exception.Message+' Select Best power efficiency in Settings > System > Power & battery > Power mode if needed.')
   }
  }
 } catch {
  $pending=$true
  Write-Output ('  [PENDING] '+$_.Exception.Message+' Select Best power efficiency for plugged in and battery in Settings > System > Power & battery > Power mode.')
 }
 Write-Output '  [OK] Verified: display 3 minutes; sleep/hibernate Never; wake password disabled on AC and battery.'
 Write-Output '  [OK] Require sign-in after absence set to Never for the SSH user.'
 Write-Output '  [INFO] New inactivity settings may require a planned sign-out/sign-in or restart to take effect; none performed.'
 Write-Output '  [INFO] An already locked session still requires its password. Organization policies may reapply locking.'
 Write-Output '  [INFO] Active power plan preserved. No reboot performed. User sign-in UI may require reopening.'
 if($pending) { exit 2 }; exit 0
} catch { [Console]::Error.WriteLine('  [ERROR] '+$_.Exception.Message); exit 1 }
'''


DELL_OPTIMIZER_SCRIPT = r'''
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
 $principal=New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
 if(-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Elevated Administrator required.' }
 function FindDellApps {
  foreach($view in @([Microsoft.Win32.RegistryView]::Registry64,[Microsoft.Win32.RegistryView]::Registry32)) {
   $base=[Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine,$view)
   try {
    $root=$base.OpenSubKey('SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall')
    if($null -eq $root) { continue }
    try {
     foreach($name in $root.GetSubKeyNames()) {
      $key=$root.OpenSubKey($name)
      try {
       $display=[string]$key.GetValue('DisplayName')
       if($display.Trim() -in @('Dell Optimizer','Dell Optimizer Core')) {
        [pscustomobject]@{
         Name=$display.Trim();Code=$name;Msi=$key.GetValue('WindowsInstaller',0)
         Version=[string]$key.GetValue('DisplayVersion')
         UninstallString=[string]$key.GetValue('UninstallString')
         QuietUninstallString=[string]$key.GetValue('QuietUninstallString')
        }
       }
      } finally { if($key) { $key.Close() } }
     }
    } finally { $root.Close() }
   } finally { $base.Close() }
  }
 }
 $apps=@(FindDellApps | Sort-Object Code -Unique)
 $pending=$false
 foreach($name in @('Dell Optimizer','Dell Optimizer Core')) {
  if(-not @($apps | Where-Object Name -eq $name).Count) { Write-Output "  [OK] $name is not installed." }
 }
 # Remove the main app before its shared Core package.
 foreach($app in ($apps | Sort-Object Name)) {
  if($app.Msi -ne 1 -or $app.Code -notmatch '^\{[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}$') {
   # Dell can register both a bundle and an MSI under the same display name.
   # Defer the bundle decision: removing its MSI may also remove this entry.
   continue
  }
  # A previous uninstall may also have removed this package.
  if(-not @(FindDellApps | Where-Object Code -eq $app.Code).Count) { continue }
  Write-Output "  Uninstalling $($app.Name)..."
  $process=Start-Process -FilePath "$env:SystemRoot\System32\msiexec.exe" -ArgumentList @('/x',$app.Code,'/qn','/norestart','REBOOT=ReallySuppress') -Wait -PassThru
  if($process.ExitCode -notin @(0,1605,1614,3010)) { throw "Uninstall failed for $($app.Name): MSI exit code $($process.ExitCode)." }
  if($process.ExitCode -eq 3010) { $pending=$true; Write-Output '  [PENDING] Windows Installer requires a reboot; no reboot performed.' }
  $remaining=@(FindDellApps | Where-Object Code -eq $app.Code)
  if($remaining.Count) {
   Write-Output "  [INFO] $($app.Name) is still registered; rechecking after all MSI packages have been processed."
  } else { Write-Output "  [OK] $($app.Name) uninstall registration removed." }
 }
 # Dell's InstallShield bundle uses its registered -remove -runfromtemp
 # command with -silent. Handle only this known executable/argument pattern;
 # do not guess switches for unrelated non-MSI installers or use cmd.exe.
 $bundles=@(FindDellApps | Sort-Object Code -Unique)
 foreach($app in $bundles) {
  if($app.Msi -eq 1) { continue }
  $match=[regex]::Match($app.UninstallString,'^"(?<exe>[A-Za-z]:\\[^"\r\n]+\\DellOptimizer\.exe)"\s+-remove\s+-runfromtemp\s*$',[Text.RegularExpressions.RegexOptions]::IgnoreCase)
  if(-not $match.Success) { continue }
  $executable=$match.Groups['exe'].Value
  $directory=Split-Path -Path $executable -Parent
  $bundleRoot=Split-Path -Path $directory -Parent
  $allowedRoots=@(
   (Join-Path ${env:ProgramFiles(x86)} 'InstallShield Installation Information'),
   (Join-Path $env:ProgramFiles 'InstallShield Installation Information')
  )
  if($bundleRoot -notin $allowedRoots -or
     (Split-Path -Path $directory -Leaf) -notmatch '^\{[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}$') { continue }
  # Another package may have removed this bundle since the scan above.
  if(-not @(FindDellApps | Where-Object Code -eq $app.Code).Count) { continue }
  if(-not (Test-Path -LiteralPath $executable -PathType Leaf)) {
   Write-Output "  [INFO] $($app.Name): registered InstallShield executable is missing; checking remaining registrations."
   continue
  }
  Write-Output "  Uninstalling $($app.Name) using Dell's InstallShield uninstaller..."
  if($app.Version) { Write-Output "  [INFO] Installed version: $($app.Version)" }
  # This is an InstallShield Suite, whose reboot setting is a suite property.
  # Dell 6.3.4 rejects the child-installer /norestart switch with 0x8004070B.
  Write-Output '  [INFO] Silent removal; suite reboot setting: ISSUITEREBOOT=suppress.'
  try {
   $process=Start-Process -FilePath $executable -ArgumentList '-remove -runfromtemp -silent ISSUITEREBOOT=suppress' -WorkingDirectory $directory -Wait -PassThru
  } catch {
   $pending=$true
   Write-Output "  [ERROR] Could not run $($app.Name) uninstaller: $($_.Exception.Message)"
   continue
  }
  if($process.ExitCode -notin @(0,1605,1614,3010)) {
   $pending=$true
   $hexCode='0x'+$process.ExitCode.ToString('X8')
   Write-Output "  [ERROR] $($app.Name) InstallShield exit code: $($process.ExitCode) ($hexCode)."
   $suiteLog=Join-Path $directory 'DellOptimizerSuite.log'
   if(Test-Path -LiteralPath $suiteLog -PathType Leaf) {
    Write-Output "  [INFO] Dell installer log: $suiteLog"
    Get-Content -LiteralPath $suiteLog -Tail 80 -ErrorAction SilentlyContinue |
     Select-String -Pattern 'Error Message:','Original exit status:','invalid command line' |
     Select-Object -Last 4 | ForEach-Object { Write-Output ('  [INFO] '+$_.Line) }
   }
   Write-Output '  [INFO] No retry with different switches attempted. This installer needs further diagnosis.'
   continue
  }
  if($process.ExitCode -eq 3010) { $pending=$true; Write-Output '  [PENDING] Dell InstallShield requires a reboot; no reboot performed.' }
 }
 # Base the final outcome on a fresh scan after both MSI and bundle removal.
 $remainingApps=@(FindDellApps)
 foreach($name in @('Dell Optimizer','Dell Optimizer Core')) {
  $remaining=@($remainingApps | Where-Object Name -eq $name)
  if(-not $remaining.Count) {
   if(@($apps | Where-Object Name -eq $name).Count) {
    Write-Output "  [OK] ${name}: no uninstall registrations remain."
   }
   continue
  }
  $pending=$true
  foreach($app in $remaining) {
   if($app.Msi -ne 1 -or $app.Code -notmatch '^\{[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}$') {
    Write-Output "  [PENDING] ${name}: non-MSI uninstall registration remains after automatic removal attempts."
    Write-Output '  [MANUAL] Uninstall through Settings > Apps > Installed Apps, or review the installer version/logs to diagnose silent removal.'
    if($app.QuietUninstallString) {
     Write-Output "  [INFO] Registered quiet uninstall command (not executed): $($app.QuietUninstallString)"
    } elseif($app.UninstallString) {
     Write-Output "  [INFO] Registered uninstall command (not executed): $($app.UninstallString)"
    }
   } else {
    Write-Output "  [PENDING] ${name}: MSI registration remains; check after a planned reboot."
   }
  }
 }
 if($apps.Count) {
  Write-Output '  [INFO] After your next planned reboot, verify Wi-Fi and Ethernet connectivity and SSH/VNC/RDP on both IPs.'
 }
 Write-Output '  [INFO] No reboot performed. No setup helper files created.'
 if($pending) { exit 2 }; exit 0
} catch { [Console]::Error.WriteLine('  [ERROR] '+$_.Exception.Message); exit 1 }
'''


WIFI_COEXISTENCE_SCRIPT = r'''
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
 $principal=New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
 if(-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Elevated Administrator required.' }
 $base=[Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine,[Microsoft.Win32.RegistryView]::Registry64)
 try {
  $key=$base.CreateSubKey('SOFTWARE\Policies\Microsoft\Windows\WcmSvc\GroupPolicy')
  try {
   $name='fMinimizeConnections'
   if($name -notin $key.GetValueNames() -or $key.GetValueKind($name) -ne [Microsoft.Win32.RegistryValueKind]::DWord -or $key.GetValue($name) -ne 0) {
    $key.SetValue($name,0,[Microsoft.Win32.RegistryValueKind]::DWord)
    Write-Output '  [UPDATED] WcmSvc GroupPolicy: fMinimizeConnections=0 (DWORD).'
   } else { Write-Output '  [OK] fMinimizeConnections already 0 (DWORD); no change needed.' }
   if($key.GetValueKind($name) -ne [Microsoft.Win32.RegistryValueKind]::DWord -or $key.GetValue($name) -ne 0) { throw 'Wi-Fi/Ethernet policy registry verification failed.' }
  } finally { $key.Close() }
 } finally { $base.Close() }
 Write-Output '  [OK] Verified policy to allow simultaneous Wi-Fi and Ethernet connections.'
 Write-Output '  [INFO] Reboot at your next planned opportunity to apply the policy, then verify both adapters stay connected.'
 Write-Output '  [INFO] No reboot or adapter/service restart performed. Other OEM/managed policies may affect connectivity.'
 exit 0
} catch { [Console]::Error.WriteLine('  [ERROR] '+$_.Exception.Message); exit 1 }
'''


WIFI_PRIORITY_SCRIPT = r'''
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
 $adapters=@(Get-NetAdapter -Physical | Where-Object { $_.NdisPhysicalMedium -in @(1,9) -and $_.Status -ne 'Disabled' })
 Write-Output '  Current interface metrics:'
 Get-NetIPInterface | Sort-Object AddressFamily,InterfaceMetric | Format-Table InterfaceAlias,InterfaceIndex,AddressFamily,AutomaticMetric,InterfaceMetric | Out-String | Write-Output
 if(-not $adapters.Count) { Write-Output '  [PENDING] No enabled physical Wi-Fi adapters found; no metrics changed.'; exit 2 }
 $indexes=@($adapters | ForEach-Object { $_.ifIndex })
 $interfaces=@(Get-NetIPInterface | Where-Object { $_.InterfaceIndex -in $indexes })
 if(-not $interfaces.Count) { Write-Output '  [PENDING] Wi-Fi has no IP interfaces; no metrics changed.'; exit 2 }
 foreach($item in $interfaces) {
  if($item.InterfaceMetric -ne 5 -or $item.AutomaticMetric -ne 'Disabled') {
   Set-NetIPInterface -InterfaceIndex $item.InterfaceIndex -AddressFamily $item.AddressFamily -AutomaticMetric Disabled -InterfaceMetric 5
   Write-Output "  [UPDATED] $($item.InterfaceAlias) $($item.AddressFamily): manual metric 5."
  } else { Write-Output "  [OK] $($item.InterfaceAlias) $($item.AddressFamily): manual metric 5 already configured." }
 }
 $verified=@(Get-NetIPInterface | Where-Object { $_.InterfaceIndex -in $indexes })
 if($verified.Count -ne $interfaces.Count -or @($verified | Where-Object { $_.InterfaceMetric -ne 5 -or $_.AutomaticMetric -ne 'Disabled' }).Count) { throw 'Wi-Fi metric readback failed.' }
 Write-Output '  [OK] Wi-Fi manual interface metric 5 verified.'
 Get-NetIPInterface | Sort-Object AddressFamily,InterfaceMetric | Format-Table InterfaceAlias,InterfaceIndex,AddressFamily,AutomaticMetric,InterfaceMetric | Out-String | Write-Output
 Write-Output '  [INFO] Route prefix length, route metrics and VPN rules also affect traffic selection. Ethernet metrics preserved.'
 $ethernet=@(Get-NetAdapter -Physical | Where-Object { $_.NdisPhysicalMedium -eq 14 -and $_.Status -eq 'Up' })
 foreach($adapter in $ethernet) {
  if(@(Get-NetIPInterface -InterfaceIndex $adapter.ifIndex | Where-Object InterfaceMetric -le 5).Count) {
   Write-Output '  [PENDING] An active Ethernet interface has metric <=5; Wi-Fi is not strictly preferred by interface metric.'; exit 2
  }
 }
 exit 0
} catch { [Console]::Error.WriteLine('  [ERROR] '+$_.Exception.Message); exit 1 }
'''


COMPUTER_NAME_API_SCRIPT = r'''
 if (-not ('WiFiLabComputerName' -as [type])) {
  Add-Type @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;

public static class WiFiLabComputerName {
    [DllImport("kernel32.dll", EntryPoint = "SetComputerNameExW",
        CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool SetComputerNameEx(int nameType, string name);

    [DllImport("kernel32.dll", EntryPoint = "GetComputerNameExW",
        CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetComputerNameEx(int nameType, StringBuilder name, ref uint size);

    public static string ReadName(int nameType) {
        StringBuilder name = new StringBuilder(256);
        uint size = (uint)name.Capacity;
        if (!GetComputerNameEx(nameType, name, ref size))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        return name.ToString();
    }
}
'@
 }
'''


CLIENT_NAMES_SCRIPT = r'''
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
''' + COMPUTER_NAME_API_SCRIPT + r'''
 $computer=Get-CimInstance Win32_ComputerSystem
 $pending=Get-ItemPropertyValue 'HKLM:\SYSTEM\CurrentControlSet\Control\ComputerName\ComputerName' -Name ComputerName
 $pendingDns=Get-ItemPropertyValue 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters' -Name 'NV Hostname'
 [pscustomobject]@{
  Current=[WiFiLabComputerName]::ReadName(4)
  CurrentDns=[WiFiLabComputerName]::ReadName(5)
  Configured=$pending
  ConfiguredDns=$pendingDns
  DomainJoined=[bool]$computer.PartOfDomain
 } | ConvertTo-Json -Compress
 exit 0
} catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }
'''


RENAME_COMPUTER_SCRIPT = r'''
param([string]$requested)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
 if($requested -notmatch '^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$' -or $requested -notmatch '[A-Za-z]') { throw 'Invalid DNS hostname. Use 1-63 ASCII letters, digits or hyphens, not all digits, without leading/trailing hyphens.' }
 $computer=Get-CimInstance Win32_ComputerSystem
 if($computer.PartOfDomain) { Write-Output '  [PENDING] Domain-joined client: rename through your domain administration process.'; exit 2 }
''' + COMPUTER_NAME_API_SCRIPT + r'''
 $active=[WiFiLabComputerName]::ReadName(4)
 $activeDns=[WiFiLabComputerName]::ReadName(5)
 $expectedNetbios=$requested.Substring(0,[Math]::Min(15,$requested.Length)).ToUpperInvariant()
 $path='HKLM:\SYSTEM\CurrentControlSet\Control\ComputerName\ComputerName'
 $tcpipPath='HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters'
 $configured=Get-ItemPropertyValue $path -Name ComputerName
 $configuredDns=Get-ItemPropertyValue $tcpipPath -Name 'NV Hostname'
 if($configuredDns -ine $requested -or $configured -ine $expectedNetbios) {
  # One naming call: Windows derives NetBIOS from the full DNS hostname.
  # 5 = ComputerNamePhysicalDnsHostname. No direct name-registry writes.
  if(-not [WiFiLabComputerName]::SetComputerNameEx(5,$requested)) {
   $errorCode=[Runtime.InteropServices.Marshal]::GetLastWin32Error()
   throw "SetComputerNameExW failed. Windows error: $errorCode"
  }
  Write-Output "  [UPDATED] Configured DNS hostname: $requested"
  Write-Output "  [UPDATED] Windows-derived NetBIOS / ComputerName: $expectedNetbios"
 } else {
  Write-Output "  [OK] Configured DNS hostname: $configuredDns"
  Write-Output "  [OK] Configured NetBIOS / ComputerName: $configured"
 }
 if((Get-ItemPropertyValue $tcpipPath -Name 'NV Hostname') -ine $requested) { throw 'Configured DNS hostname readback failed.' }
 if((Get-ItemPropertyValue $path -Name ComputerName) -ine $expectedNetbios) { throw 'Windows-derived NetBIOS name readback failed.' }
 # Keep the existing local automatic-login account usable after the rename.
 $key=[Microsoft.Win32.Registry]::LocalMachine.OpenSubKey('SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon',$true)
 try {
  if($key.GetValue('AutoAdminLogon') -eq '1') {
   $domain=[string]$key.GetValue('DefaultDomainName')
   if($domain -in @($active,$configured) -and $domain -ine $expectedNetbios) {
    $key.SetValue('DefaultDomainName',$expectedNetbios,[Microsoft.Win32.RegistryValueKind]::String)
    if($key.GetValue('DefaultDomainName') -ine $expectedNetbios) { throw 'Automatic-login domain readback failed.' }
    Write-Output '  [UPDATED] Local automatic-login computer domain for the new name.'
   }
  }
 } finally { if($key) { $key.Close() } }
 if($activeDns -ine $requested -or $active -ine $expectedNetbios -or
    (Get-ItemPropertyValue $tcpipPath -Name Hostname) -ine $requested) {
  Write-Output '  [PENDING] Saved names verified. Reboot, then verify the active DNS hostname and NetBIOS name. No reboot performed.'
  exit 2
 }
 Write-Output '  [OK] Active DNS hostname, registry Hostname/NV Hostname and NetBIOS / ComputerName verified.'
 exit 0
} catch { [Console]::Error.WriteLine('  [ERROR] '+$_.Exception.Message); exit 1 }
'''


WIFIAGENT_DESKTOP_SCRIPT = r'''
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
 $desktop=[Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
 if([string]::IsNullOrWhiteSpace($desktop)) { throw 'Cannot resolve the SSH user Desktop folder.' }
 [void][IO.Directory]::CreateDirectory($desktop)
 Write-Output ('WIFIAGENT_DESKTOP_B64='+[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($desktop)))
 exit 0
} catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }
'''


WIFIAGENT_EXTRACT_SCRIPT = r'''
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
 $c=[Console]::In.ReadToEnd() | ConvertFrom-Json
 if((Get-FileHash -LiteralPath $c.archive -Algorithm SHA256).Hash -ine $c.sha256) { throw 'Uploaded WiFiAgent ZIP checksum mismatch; extraction stopped.' }
 Write-Output '  [OK] Uploaded WiFiAgent ZIP SHA256 verified.'
 Expand-Archive -LiteralPath $c.archive -DestinationPath $c.desktop -Force
 $package=Join-Path $c.desktop $c.folder
 foreach($relative in @('install.ps1','launcher.ps1','wifiagent.app\wifiagent.exe')) {
  if(-not (Test-Path -LiteralPath (Join-Path $package $relative) -PathType Leaf)) { throw "Extracted package is missing $relative" }
 }
 Write-Output "  [OK] Extracted package: $package"
 Write-Output '  [OK] install.ps1 is ready to run manually in an Administrator PowerShell window.'
 Write-Output '  [INFO] ZIP and extracted package retained on Desktop. Installer was not executed.'
 exit 0
} catch { [Console]::Error.WriteLine('  [ERROR] '+$_.Exception.Message); exit 1 }
'''


class ConsoleReport:
    """Console presentation only; no SSH commands or configuration decisions."""
    def __init__(self):
        self.color = sys.stdout.isatty() and 'NO_COLOR' not in os.environ
        self.current = 'Startup'
        self.sections = {}
        self.account = None
        self.winlogon_heading = False
        self.started = time.monotonic()
        self.blank = True
        self.manual_context = False

    def emit(self, text='', error=False):
        if error and self.color:
            text = '\033[31m' + text + '\033[0m'
        builtins.print(text, flush=True)
        self.blank = not text or text.endswith('\n')

    def space(self):
        if not self.blank:
            self.emit()

    def record(self, status, message):
        entries = self.sections.setdefault(self.current, [])
        if (status, message) not in entries:
            entries.append((status, message))

    def registry_heading(self):
        if not self.winlogon_heading:
            self.emit(r'  Registry: HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon')
            self.winlogon_heading = True

    def line(self, line, remote=False, stderr=False):
        line = line.rstrip('\r')
        text = line.strip()
        if not text:
            self.space()
            return
        if re.match(r'^3\.\d+(?:\.\d+)?\.\s+\S', text) or text.startswith('Cleaning up remote setup files'):
            self.current = text if text.startswith('3.') else 'Cleanup'
            self.sections.setdefault(self.current, [])
            self.manual_context = False
            self.space()
            if text.startswith('3.'):
                self.emit('=' * 64)
            self.emit(text)
            if text.startswith('3.'):
                self.emit('=' * 64)
            self.emit()
            return
        if text.startswith('[RECOMMENDED]'):
            self.current = 'Next steps'
        tag = re.search(r'\[(OK|UPDATED|ERROR|PENDING|WARNING|WARN|MANUAL|SKIPPED|INFO|NOTE|RECOMMENDED)\]', text)
        status = tag.group(1) if tag else ('ERROR' if stderr else None)
        if status == 'WARN':
            status = 'WARNING'
        if text.startswith('Setup failed:'):
            status = 'ERROR'
        if status:
            self.manual_context = status == 'MANUAL'
            self.record(status, text)
            if text == '[INFO] Keeping configured system name; no changes requested.':
                self.record('SKIPPED', text)
        elif self.manual_context:
            entries = self.sections[self.current]
            previous_status, previous_text = entries[-1]
            entries[-1] = (previous_status, previous_text + '\n    ' + text)
        # Never filter errors, warnings or pending diagnostics.
        if status in {'ERROR', 'WARNING', 'PENDING'}:
            self.emit('  ' + text, error=status == 'ERROR')
            return
        if self.current.startswith('3.3.'):
            if text.startswith('Account: '):
                self.account = text.removeprefix('Account: ')
            changed = re.fullmatch(r'\[UPDATED\] Winlogon: (\w+)', text)
            if changed:
                self.registry_heading()
                name = changed.group(1)
                value = {'AutoAdminLogon': '1', 'DefaultUserName': self.account,
                         'DefaultPassword': '[hidden]'}.get(name)
                self.emit(f'  [UPDATED] {name}' + (f' = {value}' if value is not None else ' (updated)'))
                return
            verified = re.fullmatch(r'\[OK\] Automatic admin login configured and verified for (.+)\\([^\\]+)', text)
            if verified:
                self.registry_heading()
                domain, account = verified.groups()
                self.emit('  [OK] Verified registry values (REG_SZ):')
                for name, value in (('AutoAdminLogon', '1'), ('DefaultUserName', account),
                                    ('DefaultDomainName', domain), ('DefaultPassword', '[hidden]')):
                    self.emit(f'    - {name} = {value}')
                return
        if self.current.startswith('3.8.'):
            registry_value = re.fullmatch(r'\[(OK|UPDATED)\] (EnableGoodbye|DelayLockInterval|InactivityTimeoutSecs|ScreenSaveActive|ScreenSaverIsSecure)(.*)', text)
            if registry_value:
                state, name, suffix = registry_value.groups()
                values = {'EnableGoodbye': '0 (Dynamic Lock off)', 'DelayLockInterval': '-1 (Never)',
                          'InactivityTimeoutSecs': '0 (Disabled)', 'ScreenSaveActive': '0 (Off)',
                          'ScreenSaverIsSecure': '0 (Off)'}
                path = re.search(r' \((.+)\)', suffix)
                self.emit(f'  [{state}] {name}' + (f' ({path.group(1)})' if path else '') + f': {values[name]}')
                return
            power = re.fullmatch(r'\[(OK|UPDATED)\] (Display timeout|Sleep timeout|Hibernate timeout|Password on wake|Closing the lid) \((ac|dc)\)(?:=(\d+)| already matches\.)', text)
            if power:
                state, name, source, number = power.groups()
                expected = {'Display timeout': ('180', '3 minutes'), 'Sleep timeout': ('0', 'Never'),
                            'Hibernate timeout': ('0', 'Never'), 'Password on wake': ('0', 'Off'),
                            'Closing the lid': ('0', 'Do nothing')}
                raw, readable = expected[name]
                # Map only the values used by the unchanged setup script.
                value = readable if number in (None, raw) else number
                source = 'plugged in' if source == 'ac' else 'on battery'
                self.emit(f'  [{state}] {name} ({source}): {value}')
                return
            if text.startswith('[OK] Closing the lid ('):
                return  # Already printed as an individual setting above.
        if text.startswith('Copying ') and self.current.startswith('3.2.'):
            self.emit('  SCP / SFTP upload: ' + text.removeprefix('Copying '))
        elif text.startswith('[OK] Installer saved permanently: '):
            self.emit('  [OK] Retained installer (Downloads): ' + text.split(': ', 1)[1])
        elif self.current.startswith('3.13.') and text.startswith('Use 1–63 ASCII '):
            self.emit(text)
        else:
            vnc = self.current.startswith('3.2.')
            if vnc and (text.startswith(('Reapplying TightVNC', 'Installing TightVNC', 'Checking VNC connectivity', 'Use the VNC_PASSWORD', '[INFO] Verify desktop'))):
                self.space()
            self.emit('  ' + text if not remote or status else line)
            if vnc and text.startswith(('Reapplying TightVNC', 'Installing TightVNC', 'Use the VNC_PASSWORD')):
                self.space()

    def command_result(self, status):
        if status:
            self.line(f"[{'PENDING' if status == 2 else 'ERROR'}] Remote command returned exit code {status}; review this section.")

    def summary(self, exit_code):
        self.emit('\n\n' + '=' * 64)
        self.emit('SETUP SUMMARY')
        self.emit('=' * 64)
        errors = sum(s == 'ERROR' for entries in self.sections.values() for s, _ in entries)
        pending = sum(s in {'PENDING', 'WARNING'} for entries in self.sections.values() for s, _ in entries)
        counts = {status: sum(s == status for entries in self.sections.values() for s, _ in entries)
                  for status in ('OK', 'UPDATED', 'MANUAL', 'SKIPPED')}
        self.emit(f"  OK: {counts['OK']} | UPDATED: {counts['UPDATED']} | MANUAL: {counts['MANUAL']} | SKIPPED: {counts['SKIPPED']}")
        self.emit(f'  ERRORS: {errors} | PENDING / WARNINGS: {pending}', error=bool(errors))
        self.emit()
        attention = []
        for title, entries in self.sections.items():
            statuses = {s for s, _ in entries}
            if title == 'Next steps' and statuses == {'RECOMMENDED'}:
                continue
            label = next((s for s in ('ERROR', 'PENDING', 'WARNING', 'MANUAL', 'UPDATED', 'OK', 'SKIPPED', 'RECOMMENDED') if s in statuses), 'REVIEW')
            self.emit(f'  {label:11} {title}', error=label == 'ERROR')
            attention.extend((title, status, message) for status, message in entries if status in {'ERROR', 'PENDING', 'WARNING', 'MANUAL'})
        if attention:
            self.emit('\n' + '*' * 64)
            self.emit('MANUAL ACTIONS / ITEMS TO REVIEW')
            self.emit('*' * 64)
            self.emit()
            review_sections = {}
            for title, status, message in sorted(attention, key=lambda item: {'ERROR': 0, 'PENDING': 1, 'WARNING': 1, 'MANUAL': 2}.get(item[1], 3)):
                review_sections.setdefault(title, []).append((status, message))
            for title, items in review_sections.items():
                self.emit(title)
                for status, message in items:
                    for line in message.splitlines():
                        self.emit('  ' + line.strip(), error=status == 'ERROR')
                self.emit()
        if any(status == 'RECOMMENDED' for entries in self.sections.values() for status, _ in entries):
            self.emit('\nReboot the device for changes to take effect; some settings require a reboot. No automatic reboot was performed.', error=True)
        self.emit(f'\nSetup exit code: {exit_code} | Elapsed: {time.monotonic() - self.started:.0f}s')
        self.emit('Counts refer to reported checks. Only reached sections are listed; review pending checks above.')


REPORT = None


def print(*values, sep=' ', end='\n', file=None, flush=False):
    """Format this module's console output without changing setup operations."""
    if REPORT is None:
        return builtins.print(*values, sep=sep, end=end, file=file, flush=flush)
    text = sep.join(str(value) for value in values)
    for line in text.splitlines():
        REPORT.line(line, stderr=file is sys.stderr)


class RemoteConsole:
    """Decode SSH chunks without changing the raw output returned to setup code."""
    def __init__(self, stderr=False):
        self.decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self.buffer = ''
        self.xml = ''
        self.stderr = stderr

    def feed(self, chunk, final=False):
        self.buffer += self.decoder.decode(chunk, final=final)
        while '\n' in self.buffer:
            line, self.buffer = self.buffer.split('\n', 1)
            self.line(line)
        if final:
            if self.buffer:
                self.line(self.buffer)
                self.buffer = ''
            if self.xml:
                REPORT.line('[WARNING] Could not decode PowerShell diagnostics; raw output follows.')
                REPORT.emit(self.xml)
                self.xml = ''

    def line(self, line):
        stripped = line.strip().lstrip('\ufeff')
        if stripped == '#< CLIXML':
            return
        if self.xml or stripped.startswith('<Objs'):
            self.xml += line + '\n'
            try:
                root = ET.fromstring(self.xml.strip())
            except ET.ParseError:
                return
            self.xml = ''
            for element in root:
                stream = element.get('S', '').lower()
                if stream == 'progress':
                    continue
                text = ''.join(element.itertext())
                text = re.sub(r'_x([0-9A-Fa-f]{4})_', lambda m: chr(int(m.group(1), 16)), text)
                prefix = {'error': '[ERROR] ', 'warning': '[WARNING] ', 'verbose': '[INFO] ', 'debug': '[INFO] '}.get(stream, '')
                for part in text.splitlines():
                    REPORT.line(prefix + part, remote=True, stderr=self.stderr and not prefix)
            return
        REPORT.line(line, remote=True, stderr=self.stderr)



class ConfirmHostKey(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        fingerprint = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
        print(f"First connection to {hostname}: {key.get_name()} SHA256:{fingerprint}")
        if input("Verify this fingerprint with the client. Trust and save it? [y/N]: ").strip().lower() != "y":
            raise paramiko.SSHException("Host key was not accepted")
        client.get_host_keys().add(hostname, key.get_name(), key)
        client.save_host_keys(str(Path.home() / ".ssh" / "known_hosts"))


def powershell_command(script):
    """EncodedCommand avoids shell quoting differences between Windows SSH shells."""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    return "powershell.exe -NoLogo -NoProfile -NonInteractive -OutputFormat Text -ExecutionPolicy Bypass -EncodedCommand " + encoded


def powershell_file_command(path):
    # Encode only the short invocation, never the full setup script. Windows cmd.exe
    # limits command lines to 8191 characters; UTF-16/base64 expands script text.
    literal = to_windows_path(path).replace("'", "''")
    return powershell_command("& '" + literal + "'; exit $LASTEXITCODE")


def to_windows_path(path):
    path = path.replace("/", "\\")
    if len(path) > 3 and path[0] == "\\" and path[1].isalpha() and path[2] == ":":
        return path[1:]
    return path


def run(ssh, command, data=None, timeout=90, stream=False, progress_interval=None):
    """Mac-style runner, draining both SSH streams and enforcing a deadline."""
    started = time.monotonic()
    deadline = started + timeout
    next_progress = started + progress_interval if progress_interval else None
    stdin, stdout, _ = ssh.exec_command(command, timeout=timeout)
    channel = stdout.channel
    chunks = []
    last_stream_chunk = b""
    consoles = (RemoteConsole(), RemoteConsole(stderr=True)) if stream and REPORT else None
    try:
        channel.settimeout(max(0.1, deadline - time.monotonic()))
        if data is not None:
            stdin.write(data)
            stdin.flush()
        channel.shutdown_write()
        while True:
            for stream_index, (ready, receive) in enumerate(((channel.recv_ready, channel.recv),
                                   (channel.recv_stderr_ready, channel.recv_stderr))):
                if ready():
                    chunk = receive(65536)
                    chunks.append(chunk)
                    if stream:
                        last_stream_chunk = chunk
                        if consoles:
                            consoles[stream_index].feed(chunk)
                        else:
                            print(chunk.decode("utf-8", errors="replace"), end="", flush=True)
            if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                if stream and last_stream_chunk and not last_stream_chunk.endswith((b"\n", b"\r")):
                    print(flush=True)
                status = channel.recv_exit_status()
                if REPORT:
                    if consoles:
                        for console in consoles:
                            console.feed(b'', final=True)
                        consoles = None
                    REPORT.command_result(status)
                return status, b"".join(chunks).decode("utf-8", errors="replace")
            now = time.monotonic()
            if next_progress is not None and now >= next_progress:
                print(f"  [INFO] Remote check still running ({int(now - started)}s elapsed)...", flush=True)
                next_progress = now + progress_interval
            if now >= deadline:
                raise TimeoutError("Remote command timed out; the remote installer may still be running. Check it before rerunning.")
            time.sleep(0.05)
    finally:
        channel.close()
        if consoles:
            for console in consoles:
                console.feed(b'', final=True)


def cleanup_remote_files(ssh, remote_paths, remote_dir):
    """Remove only files reserved by this invocation, as in the Mac helper."""
    try:
        with ssh.open_sftp() as sftp:
            sftp.get_channel().settimeout(15)
            for path in list(reversed(remote_paths)):
                try:
                    sftp.remove(path)
                except OSError as exc:
                    if exc.errno != errno.ENOENT:
                        raise
                remote_paths.remove(path)
            if remote_dir:
                sftp.rmdir(remote_dir)
        return True
    except (OSError, paramiko.SSHException, EOFError) as exc:
        print(f"  [PENDING] Temporary installer cleanup failed: {exc}", file=sys.stderr)
        return False


def check_vnc(ip):
    print("  Checking VNC connectivity...", flush=True)
    try:
        with socket.create_connection((ip, 5900), timeout=5) as connection:
            connection.settimeout(5)
            banner = b""
            while len(banner) < 12:
                part = connection.recv(12 - len(banner))
                if not part:
                    break
                banner += part
            if not banner.startswith(b"RFB ") or len(banner) != 12:
                raise OSError("port 5900 did not return a complete VNC protocol greeting")
        print("  [OK] VNC reachable: TCP 5900")
        return False
    except OSError as exc:
        print(f"  [PENDING] VNC is not reachable from this controller: {exc}")
        print("  Check the TightVNC Server service, firewall, and network access on the client.")
        return True


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ip", help="IP address of the Windows client")
    parser.add_argument("--port", type=int, default=SSH_PORT, help="SSH port (default: 22)")
    parser.add_argument("--banner-timeout", type=float, default=SSH_BANNER_TIMEOUT,
                        help="Seconds to wait for the SSH greeting (default: 60)")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535 or args.banner_timeout <= 0:
        parser.error("port must be 1–65535 and banner-timeout must be positive")
    return args


def validate_vnc_password(password):
    # Classic VNC authentication is limited to eight bytes. Quotes are excluded
    # because this value must also be passed as a Windows MSI property.
    if not password or len(password) > 8 or any(ord(c) < 32 or ord(c) > 126 or c == '"' for c in password):
        raise ValueError('VNC_PASSWORD must contain 1–8 printable ASCII characters, excluding double quotes')


def configure_auto_login(ssh, ssh_password):
    print("\n3.3. Enable Automatic Admin Login", flush=True)
    username = AUTO_LOGIN_USERNAME or SSH_USERNAME
    password = AUTO_LOGIN_PASSWORD if AUTO_LOGIN_PASSWORD is not None else ssh_password
    if not username or any(c in username for c in "\\/@:\r\n\0"):
        raise ValueError("AUTO_LOGIN_USERNAME must be a plain local account name")
    if not password or any(c in password for c in "\r\n\0"):
        raise ValueError("Automatic-login password must be nonempty without newline/NUL")
    print(f"  Account: {username}")
    print("  [INFO] Windows stores the automatic-login password as readable text in the Winlogon registry.")
    paths = []
    directory = None
    try:
        with ssh.open_sftp() as sftp:
            sftp.get_channel().settimeout(30)
            home = sftp.normalize(".").replace("\\", "/")
            candidate = posixpath.join(home, ".windows-autologin-setup-" + uuid.uuid4().hex)
            sftp.mkdir(candidate)
            directory = candidate
            path = posixpath.join(directory, "Configure-AutoLogin.ps1")
            paths.append(path)
            sftp.putfo(io.BytesIO(AUTO_LOGIN_SCRIPT.encode("utf-8-sig")), path, confirm=True)
        # Credentials only travel on encrypted stdin, never in the helper or argv.
        payload = json.dumps(dict(username=username, password=password), ensure_ascii=True) + "\n"
        status, _ = run(ssh, powershell_file_command(path), payload, timeout=90, stream=True)
        if status not in (0, 2):
            raise RuntimeError("Automatic login setup failed; review section 3.3 above.")
        pending = status == 2
    finally:
        if directory:
            print("  Cleaning up automatic-login helper...", flush=True)
            cleaned = cleanup_remote_files(ssh, paths, directory)
            if cleaned:
                print("  [OK] Temporary automatic-login helper: Removed")
    return pending or not cleaned


def check_ping(ip):
    print("  Checking ICMPv4 ping from this controller...", flush=True)
    try:
        # Resolve to an IPv4 address before invoking ping; a hostname must never
        # be interpreted as command-line options by the native ping program.
        address = socket.gethostbyname(ip)
        count_flag = "-n" if sys.platform == "win32" else "-c"
        result = subprocess.run(["ping", count_flag, "3", address], capture_output=True,
                                text=True, timeout=15, check=False)
        if result.returncode:
            print("  [PENDING] Ping failed from this controller; check the network path and upstream ICMP filtering.")
            if result.stdout.strip():
                print(result.stdout.strip())
            if result.stderr.strip():
                print(result.stderr.strip())
            return True
        print(f"  [OK] Client {address} responds to ping from this controller.")
        return False
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"  [PENDING] Controller ping could not complete: {exc}")
        return True


def configure_icmp(ssh, ip):
    print("\n3.4. Enable ICMP (Ping)", flush=True)
    print("  Applying lab settings: disable Domain/Private/Public firewall profiles and allow ICMPv4 Echo Request.")
    status, _ = run(ssh, powershell_command(ICMP_SCRIPT), timeout=90, stream=True)
    if status:
        raise RuntimeError("Firewall/ICMP configuration failed; review section 3.4 above.")
    return check_ping(ip)


def configure_bsod_recovery(ssh):
    print("\n3.5. Automatic Recovery from BSOD", flush=True)
    status, _ = run(ssh, powershell_command(BSOD_RECOVERY_SCRIPT), timeout=30, stream=True)
    if status:
        raise RuntimeError("BSOD recovery configuration failed; review section 3.5 above.")


def configure_rdp(ssh, ip):
    print("\n3.6. Enable Remote Desktop Protocol (RDP)", flush=True)
    status, output = run(ssh, powershell_command(RDP_SCRIPT), timeout=60, stream=True)
    if status == 2:
        return True
    if status:
        raise RuntimeError("RDP configuration failed; review section 3.6 above.")
    match = re.search(r"RDP port: (\d+)", output)
    if not match or not 1 <= int(match.group(1)) <= 65535:
        raise RuntimeError("RDP verification did not return a valid listening port.")
    port = int(match.group(1))
    try:
        with socket.create_connection((ip, port), timeout=5):
            pass
        print(f"  [OK] RDP TCP {port} reachable from this controller.")
    except OSError as exc:
        print(f"  [PENDING] RDP TCP {port} not reachable from this controller: {exc}")
        return True
    print(f"  Connect using an RDP client: {ip}:{port} (Windows account: {SSH_USERNAME})")
    print("  [INFO] Verify desktop login in your RDP client; TCP reachability does not verify authentication.")
    return False


def configure_power(ssh):
    print("\n3.8. Power Settings Configuration", flush=True)
    print("  Starting Windows power-settings check (timeout: 120 seconds)...", flush=True)
    # A single base64 line is explicitly delimited; do not wait for Windows SSH
    # to signal stdin EOF before executing the script.
    launcher = "Write-Output '  [INFO] PowerShell ready; checking power settings...'; $source=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadLine())); & ([scriptblock]::Create($source))"
    source = base64.b64encode(POWER_SCRIPT.encode("utf-8")).decode("ascii") + "\n"
    try:
        status, _ = run(ssh, powershell_command(launcher), source, timeout=120,
                        stream=True, progress_interval=15)
    except TimeoutError:
        print("  [PENDING] Power-settings check timed out; verification is incomplete.")
        print("  The remote command may still be running. Check it before retrying; some settings may already be applied.")
        return True
    if status == 2:
        return True
    if status:
        raise RuntimeError("Power configuration failed; review section 3.8 above.")
    return False


def configure_dell_optimizer(ssh):
    print("\n3.9.1. Uninstall Dell Optimizer and Dell Optimizer Core", flush=True)
    while True:
        try:
            choice = input("  Uninstall Dell Optimizer and Dell Optimizer Core? [y/N]: ").strip().lower()
        except EOFError:
            choice = "n"
        if choice in ("", "n", "no"):
            print("  [SKIPPED] Dell Optimizer removal skipped.")
            return False
        if choice in ("y", "yes"):
            break
        print("  Please enter yes or no.")
    launcher = "$source=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadToEnd())); & ([scriptblock]::Create($source))"
    source = base64.b64encode(DELL_OPTIMIZER_SCRIPT.encode("utf-8")).decode("ascii")
    status, _ = run(ssh, powershell_command(launcher), source, timeout=900, stream=True)
    if status not in (0, 2):
        print("  [PENDING] Dell Optimizer removal failed; review section 3.9.1 above. Continuing the remaining setup.")
        return True
    return status == 2


def configure_wifi_coexistence(ssh):
    print("\n3.10. Force Wi-Fi to Stay Connected When Ethernet is Active", flush=True)
    status, _ = run(ssh, powershell_command(WIFI_COEXISTENCE_SCRIPT), timeout=30, stream=True)
    if status:
        raise RuntimeError("Wi-Fi/Ethernet coexistence configuration failed; review section 3.10 above.")


def configure_wifi_priority(ssh):
    print("\n3.11. Prioritize Wi-Fi Interface Over Ethernet", flush=True)
    print("  Checking Wi-Fi interface metrics; applying changes only if needed...", flush=True)
    try:
        status, _ = run_script_stdin(ssh, WIFI_PRIORITY_SCRIPT, timeout=60)
    except (OSError, paramiko.SSHException, EOFError) as exc:
        print(f"  [PENDING] Wi-Fi priority could not be verified: {exc}")
        print("  Reconnect and rerun if the network change interrupted SSH.")
        return True
    return status != 0


def run_script_stdin(ssh, script, timeout=60, progress_interval=None):
    launcher = "$source=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadLine())); & ([scriptblock]::Create($source))"
    source = base64.b64encode(script.encode("utf-8")).decode("ascii") + "\n"
    return run(ssh, powershell_command(launcher), source, timeout=timeout, stream=True,
               progress_interval=progress_interval)


def prompt_hostname():
    print("\nUse 1–63 ASCII letters, digits, or hyphens; start/end with a letter or digit.")
    print("  Include at least one letter. Example: ARISTA-13F7-Win-BE-168-107")
    print("  Windows derives NetBIOS / ComputerName from the first 15 characters (uppercase).")
    print("  [NOTE] Keep those first 15 characters unique across clients.")
    while True:
        try:
            hostname = input("\nEnter full DNS hostname (Enter to keep current): ").strip()
        except EOFError:
            return None
        if not hostname:
            return None
        if (re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", hostname)
                and re.search(r"[A-Za-z]", hostname)):
            return hostname
        print("  Invalid DNS hostname. Use 1–63 letters/digits/hyphens, not all digits, without spaces, dots or leading/trailing hyphens.")


def configure_hostname(ssh):
    print("\n3.13. Configure System Name", flush=True)
    try:
        status, output = run(ssh, powershell_command(CLIENT_NAMES_SCRIPT), timeout=30)
        if status:
            raise ValueError("Could not read current computer names.")
        # PowerShell may mix progress CLIXML into the combined SSH streams.
        payload = next((line.strip() for line in output.splitlines() if line.strip().startswith('{')), '')
        names = json.loads(payload)
        print(f"  Current DNS hostname: {names['CurrentDns']}")
        print(f"  Current NetBIOS / ComputerName: {names['Current']}")
        print(f"\n  Configured DNS hostname: {names['ConfiguredDns']}")
        print(f"  Configured NetBIOS / ComputerName: {names['Configured']}")
        if names['DomainJoined']:
            print("  [PENDING] Domain-joined client: rename through your domain administration process.")
            return True
        hostname = prompt_hostname()
        if hostname is None:
            print("  [INFO] Keeping configured names; no changes requested.")
            return False
        # Send script and JSON as separate lines over encrypted stdin. A short
        # launcher avoids cmd.exe's 8191-character command-line limit; ReadLine
        # also avoids waiting for SSH stdin EOF before executing the rename.
        launcher = "$source=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadLine())); $config=[Console]::In.ReadLine() | ConvertFrom-Json; & ([scriptblock]::Create($source)) -requested $config.name"
        payload = (base64.b64encode(RENAME_COMPUTER_SCRIPT.encode('utf-8')).decode('ascii')
                   + '\n' + json.dumps({'name': hostname}) + '\n')
        status, _ = run(ssh, powershell_command(launcher), payload,
                        timeout=60, stream=True)
        if status not in (0, 2):
            raise ValueError("System rename or automatic-login domain verification failed.")
        return status == 2
    except (OSError, paramiko.SSHException, EOFError, ValueError, KeyError, TypeError) as exc:
        print(f"  [PENDING] System name configuration incomplete: {exc}")
        print("  Rerun to finish; any changes already applied remain in effect.")
        return True


def configure_wifiagent(ssh):
    """Prepare the Desktop package; installation remains manual, matching Mac."""
    print("\n3.14. WiFiAgent Configuration Steps", flush=True)
    while True:
        try:
            choice = input("  Do you want to SCP and extract the Wi-Fi agent ZIP on Desktop? [y/N]: ").strip().lower()
        except EOFError:
            choice = "n"
        if choice in ("", "n", "no"):
            print("  [SKIPPED] Wi-Fi agent ZIP upload skipped.")
            return False
        if choice in ("y", "yes"):
            break
        print("  Please enter yes or no.")
    try:
        if not WIFIAGENT_ARCHIVE.is_file():
            raise ValueError(f"Wi-Fi agent archive not found: {WIFIAGENT_ARCHIVE}")
        digest = hashlib.sha256(WIFIAGENT_ARCHIVE.read_bytes()).hexdigest()
        status, output = run(ssh, powershell_command(WIFIAGENT_DESKTOP_SCRIPT), timeout=30)
        match = re.search(r"^WIFIAGENT_DESKTOP_B64=([A-Za-z0-9+/=]+)\r?$", output, re.MULTILINE)
        if status or not match:
            raise RuntimeError("Could not resolve the SSH user's Desktop folder.")
        desktop = base64.b64decode(match.group(1)).decode("utf-8")
        destination = posixpath.join(desktop.replace("\\", "/"), WIFIAGENT_ARCHIVE.name)
        print(f"  Copying Wi-Fi agent ZIP to: {destination}", flush=True)
        with ssh.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            sftp.put(str(WIFIAGENT_ARCHIVE), destination, confirm=True)
        payload = json.dumps(dict(archive=to_windows_path(destination), desktop=desktop,
                                  folder=WIFIAGENT_ARCHIVE.stem, sha256=digest), ensure_ascii=True)
        print("  Verifying and extracting Wi-Fi agent ZIP...", flush=True)
        status, _ = run(ssh, powershell_command(WIFIAGENT_EXTRACT_SCRIPT), payload,
                        timeout=180, stream=True)
        if status:
            raise RuntimeError("Wi-Fi agent extraction or verification failed.")
        installer = desktop.rstrip("\\/") + "\\" + WIFIAGENT_ARCHIVE.stem + "\\install.ps1"
        literal = installer.replace("'", "''")
        print("  Run on the client in an Administrator PowerShell window:")
        print(f"    powershell.exe -NoProfile -ExecutionPolicy Bypass -File '{literal}'")
        print(f"  Manifest JSON URL (use when configuring the agent): {UPGRADE_MANIFEST_URL}")
        return False
    except (OSError, paramiko.SSHException, EOFError, ValueError, RuntimeError) as exc:
        print(f"  [PENDING] Wi-Fi agent package preparation failed: {exc}")
        return True


def main(argv=None):
    global REPORT
    args = parse_args(argv)
    REPORT = ConsoleReport()
    REPORT.emit('\n')  # two blank lines before setup output.
    password = SSH_PASSWORD or getpass.getpass("SSH password: ")
    ssh = paramiko.SSHClient()
    known_hosts = Path.home() / ".ssh" / "known_hosts"
    known_hosts.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    ssh.load_system_host_keys()
    if known_hosts.exists():
        ssh.load_host_keys(str(known_hosts))
    ssh.set_missing_host_key_policy(ConfirmHostKey())
    ssh_logger = logging.getLogger("windows_client_setup.ssh")
    ssh_logger.addHandler(logging.NullHandler())
    ssh_logger.propagate = False
    ssh.set_log_channel(ssh_logger.name)
    remote_paths = []
    remote_dir = None
    connected = False
    try:
        print("\n3.1. SSH Setup", flush=True)
        print("  [INFO] OpenSSH Server must already be enabled on the client to perform setup.")
        print(f"  Connecting to {args.ip}:{args.port}...", flush=True)
        ssh.connect(args.ip, port=args.port, username=SSH_USERNAME, password=password,
                    timeout=SSH_CONNECT_TIMEOUT, banner_timeout=args.banner_timeout,
                    auth_timeout=SSH_AUTH_TIMEOUT, allow_agent=False, look_for_keys=False)
        connected = True
        print("  [OK] SSH is enabled and login succeeded; continuing to section 3.2.", flush=True)
        status, output = run(ssh, powershell_command(PREFLIGHT_SCRIPT), timeout=30, stream=True)
        if status:
            raise RuntimeError("Windows/administrator preflight failed; no VNC settings were changed.")
        print("\n3.2. VNC Setup (TightVNC)", flush=True)
        while True:
            try:
                choice = input("  Do you want to configure VNC (TightVNC)? [y/N]: ").strip().lower()
            except EOFError:
                choice = "n"
            if choice in ("", "n", "no", "y", "yes"):
                break
            print("  Please enter yes or no.")
        pending = False
        if choice not in ("y", "yes"):
            print("  [SKIPPED] VNC setup skipped.")
        else:
            validate_vnc_password(VNC_PASSWORD)
            if not TIGHTVNC_INSTALLER.is_file():
                raise RuntimeError(f"TightVNC installer not found: {TIGHTVNC_INSTALLER}")
            digest = hashlib.sha256(TIGHTVNC_INSTALLER.read_bytes()).hexdigest()
            with ssh.open_sftp() as sftp:
                sftp.get_channel().settimeout(60)
                home = sftp.normalize(".").replace("\\", "/")
                candidate = posixpath.join(home, ".windows-vnc-setup-" + uuid.uuid4().hex)
                sftp.mkdir(candidate)
                remote_dir = candidate
                destination = posixpath.join(remote_dir, TIGHTVNC_INSTALLER.name)
                remote_paths.append(destination)  # Track partial uploads too.
                print(f"  Copying {TIGHTVNC_INSTALLER.name} to {destination}...", flush=True)
                sftp.put(str(TIGHTVNC_INSTALLER), destination, confirm=True)
                script_path = posixpath.join(remote_dir, "Configure-TightVNC.ps1")
                remote_paths.append(script_path)
                # BOM keeps Windows PowerShell 5.1's script decoding deterministic.
                sftp.putfo(io.BytesIO(VNC_SCRIPT.encode("utf-8-sig")), script_path, confirm=True)
            payload = json.dumps(dict(installer=to_windows_path(destination), sha256=digest,
                                      password=VNC_PASSWORD), ensure_ascii=True) + "\n"
            status, output = run(ssh, powershell_file_command(script_path), payload,
                                 timeout=VNC_SETUP_TIMEOUT, stream=True)
            if status:
                raise RuntimeError("TightVNC setup failed; review the output above. Some settings may already be applied.")
            pending = check_vnc(args.ip)
            print(f"\n  Connect: vnc://{args.ip}")
            print("  Use the VNC_PASSWORD configured at the top of this script (no username).")
            print("  [INFO] Verify desktop visibility and mouse/keyboard control in your VNC viewer.")
            print("  A VNC protocol greeting verifies reachability, not password authentication or desktop control.")
        auto_pending = configure_auto_login(ssh, password)
        icmp_pending = configure_icmp(ssh, args.ip)
        configure_bsod_recovery(ssh)
        rdp_pending = configure_rdp(ssh, args.ip)
        print("\n3.7. Location Services")
        print("  [MANUAL] You can turn Location Services on or off from:")
        print("  Settings > Privacy & security > Location services")
        power_pending = configure_power(ssh)
        print("\n3.9. UI Cleanup & App Removal")
        print("  [MANUAL] You can do this yourself in the Windows desktop:")
        print("  1. Open Settings > Apps > Installed Apps (or Apps & features).")
        print("  2. Uninstall unnecessary pre-installed or unused apps, such as:")
        print("     - Microsoft Teams")
        print("     - Xbox-related apps")
        print("     - OneDrive (if not required for the lab)")
        dell_pending = configure_dell_optimizer(ssh)
        configure_wifi_coexistence(ssh)
        wifi_pending = configure_wifi_priority(ssh)
        print("\n3.12. Enable Auto Update")
        print("  [MANUAL] Navigate to Settings > Windows Update:")
        print("  - Enable automatic updates.")
        print("  - Enable: Get the latest updates as soon as they're available.")
        agent_pending = configure_wifiagent(ssh)
        # Keep the interactive system-name step last, as requested.
        hostname_pending = configure_hostname(ssh)
        pending = pending or auto_pending or icmp_pending or rdp_pending or power_pending or dell_pending or wifi_pending or hostname_pending or agent_pending
        return 2 if pending else 0
    except (paramiko.SSHException, OSError, RuntimeError, ValueError, EOFError) as exc:
        print(f"Setup failed: {exc}", file=sys.stderr)
        if not connected:
            print("No client settings were changed. SSH connection/authentication did not complete.", file=sys.stderr)
            print("Enable OpenSSH Server on the target Windows client and verify the IP/port and credentials.", file=sys.stderr)
        if "Error reading SSH protocol banner" in str(exc):
            print(f"The SSH greeting was not received within {args.banner_timeout:g}s; this occurs before password authentication.\n"
                  f"Check the same IP/port using your native SSH client (port {args.port}, account {SSH_USERNAME}).", file=sys.stderr)
        return 1
    finally:
        if remote_dir:
            print("\nCleaning up remote setup files...", flush=True)
            if cleanup_remote_files(ssh, remote_paths, remote_dir):
                print("  [OK] Temporary uploads: Removed (Downloads MSI retained)")
        ssh.close()
        if connected:
            print("\n  [RECOMMENDED] Please restart the system/device to apply all changes. No automatic restart performed.")


def entrypoint():
    result = 1
    try:
        result = main()
    except KeyboardInterrupt:
        print("  [PENDING] Cancelled. Any settings already applied remain in effect.")
        result = 1
    finally:
        if REPORT is not None:
            REPORT.summary(result)
    return result


if __name__ == "__main__":
    sys.exit(entrypoint())
