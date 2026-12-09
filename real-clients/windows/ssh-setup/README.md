# Offline OpenSSH setup

Download `ssh-setup.zip` from your server, extract it, and keep both MSIs beside
`Install-OpenSSH.ps1`. No Python or Internet access is needed on the Windows PC.

Open **Windows PowerShell as Administrator**, change to the extracted folder,
and run:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Install-OpenSSH.ps1
```

Supports x64 Windows 10/11 or Windows Server, and ARM64 Windows 11 (including
Snapdragon PCs such as the Dell Latitude 5455). The script detects the Windows
architecture and selects the native x64 or ARM64 MSI automatically. Use native
64-bit Windows PowerShell from the Start menu, with the NetSecurity/NetTCPIP
PowerShell modules. x86 Windows and emulated PowerShell sessions are unsupported.
ARM64 installation has not yet been verified on a physical ARM64 PC.
The command's execution-policy override applies only to this process; enforced
organization policy can still prevent execution.

The script:

1. Verifies the bundled MSI SHA256 and installs only OpenSSH Server silently.
   If `sshd` already exists, reuses that installation without upgrading it.
2. Sets `sshd` to Automatic, starts it, validates its configuration, and restarts it.
3. Creates/replaces the `SSH-In` inbound allow rule for TCP 22 on all profiles
   and all remote addresses. Windows Firewall remains enabled.
4. Adds the installed SSH directory to Machine PATH without discarding existing
   entries. Also adds PowerShell 7 only if `pwsh.exe` is already installed there.
   PowerShell 7 is not required; the script does not change the default SSH shell.
5. Verifies automatic startup and a non-loopback TCP 22 listener owned by sshd.

Repeated runs reuse the installation and do not duplicate PATH entries or the
named firewall rule. Existing accounts, passwords, host keys and SSH configuration
are retained. Custom ports/configurations may need manual adjustment. Existing
firewall block rules or domain policy can still prevent remote connections.

First test a real login from another device:

```sh
ssh <windows-username>@<windows-ip>
```

Use an existing account allowed by the SSH configuration. For your password-based
client setup, that account needs a nonempty password and administrator access.
The script does not create accounts or enable authentication methods disabled by
existing policy. Then run your existing `client-setup/setup_windows_client.py`
from the controller as usual. Test one PC before rolling out to all devices.

Exit codes: `0` = local checks passed; `1` = failure (completed changes remain).
Fresh-install MSI logs: `SSH-Setup-Logs\install-*.log` on the Desktop of the
account running the script (normally `%USERPROFILE%\Desktop\SSH-Setup-Logs`).
The script resolves the Desktop known folder, including redirected Desktops.
No automatic reboot occurs; any MSI reboot request is printed.

## Bundled installer provenance

- Publisher repository: Microsoft PowerShell / Win32-OpenSSH
- Release: **10.4.0.0p1-Preview**. Microsoft explicitly describes it as
  **a preview release, non-production ready**; it is not a stable production MSI.
  For production machines requiring a supported Windows component, use the
  Windows Optional Feature deployment route instead.
- Release: https://github.com/PowerShell/Win32-OpenSSH/releases/tag/10.4.0.0p1-Preview
- Asset: https://github.com/PowerShell/Win32-OpenSSH/releases/download/10.4.0.0p1-Preview/OpenSSH-Win64-v10.4.0.0.msi
- SHA256 from the GitHub release asset metadata:
  `788d8643464a01eb63640a2fd746f9ed23d106b5a901a35f88dc8cd40e446ac9`
- ARM64 asset: https://github.com/PowerShell/Win32-OpenSSH/releases/download/10.4.0.0p1-Preview/OpenSSH-ARM64-v10.4.0.0.msi
- ARM64 SHA256 from the GitHub release asset metadata:
  `75fa139d8975eedb706d9180f454e2148af09d417692825f383fe00610b00e21`
- MSI instructions: https://github.com/PowerShell/Win32-OpenSSH/wiki/Install-Win32-OpenSSH-Using-MSI

The checksum is pinned in the script. Updating the installer requires reviewing
the release and changing both filename and hash in the script.
