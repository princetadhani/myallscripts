#requires -Version 5.1
#requires -RunAsAdministrator
<#
Run locally on an x64 or ARM64 Windows PC, from native Administrator PowerShell:
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Install-OpenSSH.ps1
Keep both bundled MSIs beside this script. No Internet or Python required.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$logPath = $null

try {
    if ($env:OS -ne 'Windows_NT') { throw 'Run this script on Windows.' }
    $architecture = [Environment]::GetEnvironmentVariable('PROCESSOR_ARCHITECTURE', 'Machine')
    switch ($architecture) {
        'AMD64' {
            $installerName = 'OpenSSH-Win64-v10.4.0.0.msi'
            $expectedHash = '788d8643464a01eb63640a2fd746f9ed23d106b5a901a35f88dc8cd40e446ac9'
        }
        'ARM64' {
            $installerName = 'OpenSSH-ARM64-v10.4.0.0.msi'
            $expectedHash = '75fa139d8975eedb706d9180f454e2148af09d417692825f383fe00610b00e21'
        }
        default { throw "Unsupported Windows architecture: $architecture. Use x64 or ARM64 Windows." }
    }
    if (-not [Environment]::Is64BitProcess -or $env:PROCESSOR_ARCHITECTURE -ne $architecture) {
        throw 'Open native Windows PowerShell as Administrator from the Start menu (not an x86 or emulated shell), then rerun.'
    }
    Write-Host "[INFO] Windows architecture: $architecture; installer: $installerName"

    $service = Get-Service -Name sshd -ErrorAction SilentlyContinue
    if ($null -eq $service) {
        $installer = Join-Path $PSScriptRoot $installerName
        if (-not (Test-Path -LiteralPath $installer -PathType Leaf)) {
            throw "Keep $installerName in the same folder as this script."
        }
        if ((Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash -ine $expectedHash) {
            throw 'Installer SHA256 mismatch. Copy the original MSI again; installation was not started.'
        }
        Write-Host '[OK] Official release SHA256 verified.'
        $desktop = [Environment]::GetFolderPath('Desktop')
        if ([string]::IsNullOrWhiteSpace($desktop)) { throw 'Cannot resolve the current user Desktop for MSI logs.' }
        $logDirectory = Join-Path $desktop 'SSH-Setup-Logs'
        New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
        $logPath = Join-Path $logDirectory ('install-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.log')
        Write-Host 'Installing bundled OpenSSH Server (Microsoft Preview release)...'
        $arguments = '/i "{0}" /qn /norestart ADDLOCAL=Server /L*v "{1}"' -f $installer, $logPath
        $process = Start-Process -FilePath "$env:SystemRoot\System32\msiexec.exe" -ArgumentList $arguments -Wait -PassThru
        if ($process.ExitCode -notin @(0, 3010)) {
            throw "MSI failed with exit code $($process.ExitCode). See $logPath"
        }
        if ($process.ExitCode -eq 3010) {
            Write-Warning 'The installer requests a reboot. No automatic reboot will occur.'
        }
        $service = Get-Service -Name sshd -ErrorAction Stop
    } else {
        Write-Host '[INFO] Existing OpenSSH Server found; reusing it without replacing its installation/configuration.'
    }

    # Resolve the actual service binary, including Optional Features installations.
    $serviceInfo = Get-CimInstance Win32_Service -Filter "Name='sshd'"
    $binary = [Environment]::ExpandEnvironmentVariables($serviceInfo.PathName)
    if ($binary -match '^"([^"]+)"') { $binary = $Matches[1] }
    elseif ($binary -match '^(.*?\.exe)(?:\s|$)') { $binary = $Matches[1] }
    else { throw 'Cannot resolve the sshd service executable.' }
    if (-not (Test-Path -LiteralPath $binary -PathType Leaf)) { throw "sshd executable is missing: $binary" }
    $sshDirectory = Split-Path -Parent $binary

    # Read the Machine PATH, never overwrite it with a process/user PATH.
    $machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $pathsToAdd = @($sshDirectory)
    $pwshDirectory = Join-Path $env:ProgramFiles 'PowerShell\7'
    if (Test-Path -LiteralPath (Join-Path $pwshDirectory 'pwsh.exe') -PathType Leaf) {
        $pathsToAdd += $pwshDirectory
    } else {
        Write-Host '[INFO] PowerShell 7 is not installed; its PATH entry is unnecessary and was skipped.'
    }
    foreach ($directory in $pathsToAdd) {
        $entries = @($machinePath -split ';' | ForEach-Object {
            [Environment]::ExpandEnvironmentVariables($_.Trim()).TrimEnd('\')
        })
        if ($entries -notcontains $directory.TrimEnd('\')) {
            $machinePath = $machinePath.TrimEnd(';') + ';' + $directory
            [Environment]::SetEnvironmentVariable('Path', $machinePath, 'Machine')
            Write-Host "[OK] Added to Machine PATH: $directory"
        }
        if (($env:Path -split ';') -notcontains $directory) { $env:Path += ';' + $directory }
    }

    Set-Service -Name sshd -StartupType Automatic
    # Starting sshd also creates the default configuration/host keys on a fresh install.
    if ((Get-Service sshd).Status -ne 'Running') { Start-Service -Name sshd }
    & $binary -t
    if ($LASTEXITCODE -ne 0) { throw 'sshd configuration validation failed. Check C:\ProgramData\ssh\sshd_config.' }
    $configuration = @(& $binary -T)
    if ($LASTEXITCODE -ne 0) { throw 'Could not read effective sshd configuration.' }
    if ($configuration -notcontains 'port 22') {
        throw 'Existing SSH configuration does not use TCP 22. Set Port 22 in sshd_config, or configure its custom firewall rule separately.'
    }

    # Recreate only this named rule, so repeated runs do not add duplicates.
    Get-NetFirewallRule -Name 'SSH-In' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -Name 'SSH-In' -DisplayName 'SSH (TCP 22)' -Enabled True `
        -Direction Inbound -Protocol TCP -LocalPort 22 -Action Allow -Profile Any | Out-Null
    Restart-Service -Name sshd
    (Get-Service -Name sshd).WaitForStatus('Running', [TimeSpan]::FromSeconds(30))

    $deadline = (Get-Date).AddSeconds(15)
    do {
        $serviceInfo = Get-CimInstance Win32_Service -Filter "Name='sshd'"
        $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 22 -ErrorAction SilentlyContinue |
            Where-Object { $_.OwningProcess -eq $serviceInfo.ProcessId -and $_.LocalAddress -notin @('127.0.0.1', '::1') })
        if ($listeners.Count -gt 0) { break }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    if ($listeners.Count -eq 0) { throw 'sshd is not listening on a non-loopback address on TCP 22. Check ListenAddress in sshd_config.' }
    if ($serviceInfo.StartMode -ne 'Auto') { throw 'Automatic startup verification failed.' }

    Write-Host "`n[OK] OpenSSH Server is Running; startup is Automatic."
    Write-Host '[OK] Inbound TCP 22 allowed on all Windows Firewall profiles.'
    $listeners | Select-Object LocalAddress, LocalPort | Format-Table -AutoSize
    Write-Host 'From your controller, connect using an existing Windows account with a password:'
    Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
        $_.IPAddress -ne '127.0.0.1' -and $_.IPAddress -notlike '169.254.*'
    } | ForEach-Object { Write-Host ('  ssh <windows-username>@' + $_.IPAddress) }
    Write-Host 'Local service/listener verified. Confirm a real SSH login from another device before bulk deployment.'
    Write-Host 'You can now run client-setup/setup_windows_client.py from your controller.'
    exit 0
} catch {
    [Console]::Error.WriteLine('[ERROR] ' + $_.Exception.Message)
    if ($logPath) { [Console]::Error.WriteLine('MSI log: ' + $logPath) }
    [Console]::Error.WriteLine('Any completed changes remain applied. Correct the error and rerun this script.')
    exit 1
}
