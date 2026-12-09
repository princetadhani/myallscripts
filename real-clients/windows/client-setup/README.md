# Windows client setup — VNC, automatic admin login and ICMP

`setup_windows_client.py` is a fresh implementation following the Mac script's interface and organization. Implemented sections: **3.1 SSH checks**, **3.2 VNC Setup (TightVNC)**, **3.3 Enable Automatic Admin Login**, **3.4 Enable ICMP (Ping)** **3.5 Automatic Recovery from BSOD**, **3.6 Enable Remote Desktop Protocol (RDP)**, and **3.7 Location Services (manual guidance)**.

```bash
cd /Users/prince.tadhani/myallscripts/real-clients/windows/client-setup
python3 -m pip install -r requirements.txt
python3 setup_windows_client.py 10.86.203.10
```

Arguments match `setup_mac_client.py`:

```bash
python3 setup_windows_client.py <ip> [--port 22] [--banner-timeout 60]
```

Edit `SSH_USERNAME`, `SSH_PASSWORD`, and `VNC_PASSWORD` at the top of the script. SSH credential defaults follow the Mac helper; leave `SSH_PASSWORD` blank for a hidden prompt. The VNC password defaults to **welcome**, as specified in section 3.2 of the Windows guide. Classic VNC passwords support at most eight bytes; this implementation accepts 1–8 printable ASCII characters excluding double quotes.

## Flow

1. Connect over SSH with the same timeouts and first-connection fingerprint confirmation as the Mac script. Existing changed host keys are rejected.
2. Verify Windows, 64-bit OS support, and an elevated administrator SSH session.
3. Ask `Do you want to configure VNC (TightVNC)? [y/N]:`. No/Enter skips VNC and continues to section 3.3.
4. Copy the bundled `tightvnc-2.8.85-gpl-setup-64bit.msi` over SFTP (SCP equivalent) into a unique folder under the SSH home, and verify its SHA256 on Windows.
5. Save a verified copy of the MSI in the SSH user's Downloads folder (including a redirected Downloads location when configured). The normal path is `C:\Users\Pune-Lab\Downloads\tightvnc-2.8.85-gpl-setup-64bit.msi`. This copy is retained for future use. Upload a temporary PowerShell helper and invoke it with a short command to avoid the Windows command-line length limit. Silently install TightVNC Server as a Windows service, configure password authentication and TCP 5900. For an existing `tvnserver` installation, run MSI repair with the requested settings.
6. Disable Direct3D capture with `UseD3D=0` (`REG_DWORD`) under `HKLM\SOFTWARE\TightVNC\Server`. Preserve the existing `UseMirrorDriver` value/type (or its absence) across MSI repair; a fresh installation retains its installer-selected mirror-driver default. Set the service to automatic, restart it, verify the capture settings, and create an inbound TCP 5900 allow rule. The VNC section retains the existing firewall profile state; section 3.4 subsequently disables all three profiles as requested for this lab.
7. From the controller, connect to TCP 5900 and check for a complete VNC protocol greeting.
8. Configure automatic admin login and section 3.4 firewall/ICMP and section 3.5 crash recovery and section 3.6 RDP and print section 3.7 manual location guidance, then remove this run's temporary uploads; keep the Downloads MSI.

The SSH account must already have an **elevated Administrator token**; the script cannot answer a Windows UAC prompt over SSH. It requires Windows PowerShell, `Get-FileHash`, and the NetSecurity firewall module. Administrator preflight and MSI failures stop setup. MSI exit code 3010 is reported as requiring a restart; the script does not reboot.

The VNC password travels over SSH stdin and is passed to `msiexec` locally on the target. It is not printed or embedded in the SSH command or uploaded files. The setup may restart an existing TightVNC service, interrupting active VNC sessions. Run it on the intended lab client.

Open a VNC viewer and connect to the printed address, using `VNC_PASSWORD` without a username. A protocol greeting confirms reachability; you must verify password authentication, desktop visibility, and keyboard/mouse control in the viewer.

Exit codes: `0` automated setup completed, `2` VNC connectivity, automatic-login setup/cleanup, controller ping, RDP availability/connectivity, or another automated verification is pending, `1` failure. Already-applied changes remain if a later operation fails. Temporary cleanup failures are printed for review.

## 3.3 Automatic admin login

Runs after the VNC section, including when VNC is skipped. `AUTO_LOGIN_USERNAME = None` and `AUTO_LOGIN_PASSWORD = None` reuse the SSH credentials, matching the Mac helper. To use a different existing local administrator, edit these constants. Use a plain local username.

The helper checks that the account is enabled, is a direct member of local Administrators, and passes Windows interactive credential validation. A nonempty legal logon notice is reported as pending without changing it. The helper then sets/verifies exactly these `REG_SZ` values under `HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon`:

- `AutoAdminLogon = 1`
- `DefaultUserName = <local account>`
- `DefaultDomainName = <computer name>`
- `DefaultPassword = <account password>`

Values that already match are left untouched. An existing `AutoLogonCount` limit is removed because it would stop automatic login after a limited number of boots. No account creation, password-expiry changes, passwordless-device policies, or unrelated sign-in policies are included in this section.

**Windows stores `DefaultPassword` as readable registry text.** Credentials are sent over SSH stdin, never embedded in the temporary helper or printed. The helper is deleted even if the command fails. No reboot is performed; verify actual automatic sign-in after your next planned reboot.

Validated on `10.86.88.174`: local administrator credentials accepted; all four registry values verified as strings; a second run reported no registry changes; zero setup temporary directories remained. TightVNC service, port/password-authentication settings, firewall rule and retained Downloads MSI/hash were also inspected. The user subsequently confirmed automatic sign-in worked after reboot.

## 3.4 Enable ICMP (Ping)

Runs automatically after section 3.3. As explicitly requested for this lab, disables Windows Defender Firewall for **Domain, Private and Public** profiles. This is broader than adding an ICMP exception alone. It keeps the firewall service running and does not modify Defender Antivirus.

Creates or corrects one managed rule, `WiFiLab-ICMPv4` (display name **Allow ICMP Echo Request**): inbound, enabled, allow, ICMPv4 type 8, any program/service, any local/remote IP, all profiles. The rule remains available if firewall profiles are enabled later. Existing unrelated rules are retained.

The section verifies the effective ActiveStore profile/rule settings, reports a failure if Group Policy/MDM overrides them, and sends three IPv4 pings from the controller. A repeat run leaves matching profiles/rules untouched. No temporary files are needed for this section.

Verified live on `10.86.88.174`: all three effective profiles disabled, expected ICMP rule/filter settings, successful ping on two consecutive runs, no changes on the second run, and zero remaining setup temporary folders.

## 3.5 Automatic Recovery from BSOD

Runs after section 3.4. Under `HKLM\SYSTEM\CurrentControlSet\Control\CrashControl`, ensures `AutoReboot=1` and `CrashDumpEnabled=7` as `REG_DWORD`. These select automatic restart after a system failure and Automatic memory dump. Missing or mismatched values/types are corrected; matching values are left untouched. Other CrashControl settings are retained.

Both values and their registry types are read back for verification. This section creates no remote files and does not trigger a crash or reboot. Actual dump capture/recovery is not crash-tested; dump creation also depends on Windows' existing paging/storage configuration.

Verified live on `10.86.88.174`: `AutoReboot` already matched; `CrashDumpEnabled` was updated to 7. A second run made no changes. Independent registry and `Win32_OSRecoveryConfiguration` checks confirmed automatic restart and dump type 7. Zero setup temporary folders remained.

## 3.6 Enable Remote Desktop Protocol (RDP)

Runs after section 3.5. Sets `fDenyTSConnections=0` under `HKLM\SYSTEM\CurrentControlSet\Control\Terminal Server`, starts `TermService` when needed, and enables Windows' existing `RemoteDesktop-UserMode-In-TCP` and `RemoteDesktop-UserMode-In-UDP` firewall rules when present. It does not create duplicate custom firewall rules. The firewall profiles disabled in section 3.4 stay disabled.

Existing Network Level Authentication, encryption, user/group permissions, and the configured RDP port are preserved. TermService retains its existing startup configuration unless Disabled, in which case it is restored to Windows' standard Manual/trigger-start mode. Unsupported Home/Core/Starter/Cloud editions and a policy that disables RDP are reported pending without changing RDP configuration.

Verifies the registry setting, running service, local TCP listener, and controller TCP connectivity using the actual configured port. No remote files or reboot are needed. Desktop authentication must be checked in an RDP client.

Verified on `10.86.88.174`: RDP enabled, service running, built-in TCP/UDP rules enabled, TCP 3389 reachable from the controller. A second run made no changes; existing `UserAuthentication=1` and `SecurityLayer=2` remained in place, and zero setup temporary folders remained. Connect using `10.86.88.174:3389` and the existing Windows account.

## 3.7 Location Services

Prints only manual guidance: you can turn Location Services on or off from Settings > Privacy & security > Location services. All location configuration helpers have been removed: this section does not read/write location consent, sensor overrides or service configuration, and does not start, stop or restart geolocation/capability services. It does not restore settings previously applied by older versions.

## 3.8 Power Settings Configuration

Runs after the manual location guidance. Disables Dynamic Lock (`EnableGoodbye=0`) and prints `Dynamic Lock → set to off`. Sets sign-in after absence to Never (`DelayLockInterval=0xffffffff`) for the SSH user. On both AC and battery, sets display timeout to 180 seconds, sleep and hibernate timeouts to zero (Never), password on wake to disabled, and closing the lid to Do nothing. Prints the lid action for each power source after readback and power plan activation. Sets Best power efficiency separately for plugged in (AC) and on battery (DC) using Windows 11 configured power-mode APIs, while preserving the active power plan. Hibernation remains available for manual use; unrelated power settings are retained.

Only missing or different values are changed, with registry/native power API readback. Unsupported power mode selection is reported pending. The PowerShell source is sent as a newline-delimited base64 line over SSH stdin, avoiding an EOF-dependent read and creating no remote files. The power step prints a PowerShell-ready message and a waiting message every 15 seconds. Its 120-second timeout covers command startup, input transfer and execution; a timeout reports incomplete verification as pending and lets subsequent setup steps proceed. The remote command may still be running after a timeout, so check it before retrying. No reboot occurs. User settings apply to the SSH account; reopen Settings to check the visible controls. Organization policies can affect Windows behavior.

On Windows 11 x64 and ARM64 (Snapdragon), Best power efficiency is set and read back independently for AC and DC using `PowerSetUserConfiguredACPowerMode` / `PowerSetUserConfiguredDCPowerMode` and their matching getters. GUID arguments use the pointer signatures declared by the Windows SDK. The previous `PowerSetActiveOverlayScheme` call is no longer used. Missing APIs (such as on Windows 10), unsupported devices, and readback errors are reported pending without preventing later sections from running. If pending, select **Settings > System > Power & battery > Power mode > Best power efficiency** manually for each source. Readback verifies the configured preference; Windows policy or other system signals may override the effective mode. See [Microsoft API documentation](https://learn.microsoft.com/en-us/windows/win32/api/powrprof/nf-powrprof-powersetuserconfiguredacpowermode).


Also disables the machine inactivity lock limit (`HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System\InactivityTimeoutSecs=0`, DWORD). For the SSH user, disables the screen saver and its password requirement (`ScreenSaveActive='0'`, `ScreenSaverIsSecure='0'`, REG_SZ), in both `HKCU\Control Panel\Desktop` and `HKCU\Software\Policies\Microsoft\Windows\Control Panel\Desktop`. Values and registry types are read back before reporting success. These additions have not been verified live on Windows. Existing interactive sessions may need a planned sign-out/sign-in or restart to load the new settings; the script does neither. It does not unlock an already locked session. Domain/MDM policies or other software can still impose locking.

Verified on the ARM64 PC `10.86.205.81`: both Windows 11 configured power-mode setter calls succeeded; both getters returned Best power efficiency. A second run made no changes, and the active Balanced power plan remained unchanged. This isolated test covered the power-mode block, not a full provisioning rerun or independent Settings UI inspection.

Previously verified live on `10.86.88.174`: display/sleep/hibernate settings, wake password, the effective Best power efficiency overlay, Dynamic Lock and sign-in delay values. A second run made no changes. Independent `powercfg` queries confirmed the timers and preserved Balanced plan. Zero setup temporary folders remained. The added lid-close setting has not yet been verified live. Interactive Settings UI behavior has not been independently checked.

## 3.9 UI Cleanup & App Removal

Prints manual instructions to open Settings > Apps > Installed Apps (or Apps & features) and remove unnecessary apps such as Microsoft Teams, Xbox-related apps, or OneDrive if not required for the lab. No taskbar prompt, pin configuration, button changes, registry writes or layout files are performed by this section. Removing the taskbar automation does not undo configuration already applied by older script versions on clients.

## 3.9.1 Uninstall Dell Optimizer and Dell Optimizer Core

Prompts `[y/N]` before removal; Enter, no, or end of input skips the step. Checks both 32-bit and 64-bit machine uninstall registrations for exactly Dell Optimizer and Dell Optimizer Core. Already absent packages are skipped. MSI packages are silently uninstalled by product code with automatic restart suppressed; unsupported non-MSI packages are reported pending for manual removal through Installed Apps. Other Dell applications are retained. No `Win32_Product` queries, registry deletion, or temporary helper files are used.

Checks package registration again after removal. Installer errors fail the step; restart-required results or remaining registrations are reported pending. No reboot is performed. After a planned reboot, verify Wi-Fi/Ethernet connectivity and SSH/VNC/RDP on both IPs as described in the guide. Removal has not been live-tested on the client.

## 3.10 Force Wi-Fi to Stay Connected When Ethernet is Active

Runs after section 3.9.1, including when Dell removal is skipped. Creates or corrects `HKLM\SOFTWARE\Policies\Microsoft\Windows\WcmSvc\GroupPolicy\fMinimizeConnections` to `0` as `REG_DWORD`, disabling Windows Connection Manager connection minimization. Matching values remain unchanged; unrelated policies and adapter metrics are retained. Reads back the registry value and type. No remote files, reboot, or adapter/service restart are involved.

Verified on `10.86.88.174`: first run updated the value; second run made no changes; independent registry readback confirmed DWORD 0. The guide requires a planned reboot to apply this setting. Simultaneous Wi-Fi/Ethernet behavior remains to be checked afterward; OEM software, BIOS settings, or managed policies can also affect it.

## 3.11 Prioritize Wi-Fi Interface Over Ethernet

Shows the current interface table, then sets manual metric 5 for IPv4/IPv6 interfaces on each enabled physical Wi-Fi adapter. Discovers adapters by physical medium rather than assuming a name or index. Matching settings remain unchanged; verifies the result and shows the updated table. Reports pending when no Wi-Fi adapter is found or an active Ethernet interface has metric 5 or lower. Ethernet metrics remain unchanged. Route prefix length, route metrics and VPN rules still affect actual traffic selection. No network service restart or reboot is requested.

## 3.12 Enable Auto Update

Manual instructions only. Navigate to Settings > Windows Update, enable automatic updates, and enable “Get the latest updates as soon as they're available”. The script does not change update registry values, policies or services, open Settings, create update tasks, or scan for updates.

Sections 3.7 (Location Services), 3.9 (UI Cleanup & App Removal), and 3.12 are shown as separate blocks under MANUAL ACTIONS / ITEMS TO REVIEW after SETUP SUMMARY. The review heading has asterisk separators, with a blank line between sections. Other errors, warnings and pending items remain included in the review list.

## 3.13 Configure System Name — final step

Runs last, after section 3.12; these two sections are renumbered to match execution order. Shows active and configured names, then prompts for a name; Enter keeps the configured name. Accepts 1–15 ASCII letters/digits/hyphens, with alphanumeric ends and at least one letter. The guide's long example exceeds Windows' computer-name limit; the prompt provides a shorter example. Domain-joined clients are reported pending for domain administration.

Uses `Rename-Computer` only when the configured name differs and verifies the pending name. Updates an existing local automatic-login computer domain when it matches the old active/configured name. The automatic-login step also uses the configured computer name, preserving a pending rename on reruns. Selecting the active name while a different rename is pending is reported pending without attempting an invalid same-name rename; after a planned reboot, rerun to request the previous name if needed. No reboot occurs; the active name changes after the next planned reboot. Name entry and rename behavior have controller test coverage; no live rename is performed without a name supplied by the user.

## 3.14 WiFiAgent package preparation

Runs before the final system-name prompt. As in the Mac setup script, asks `[y/N]` whether to copy and extract the package. Uses the adjacent `wifiagent-5.4.0-windows.zip`, resolving the SSH user's actual Desktop known folder (including redirected Desktop paths). Uploads over SFTP/SSH, verifies SHA256, expands the ZIP, and checks `install.ps1`, `launcher.ps1`, and `wifiagent.app\wifiagent.exe` are present. Retains the ZIP and `wifiagent-5.4.0-windows` directory on Desktop. Reruns replace the ZIP and overwrite bundled package files in that directory. No temporary helpers are created.

Prints the Administrator PowerShell command to run `install.ps1` manually and suggests this manifest URL when configuring the agent:

`https://pune-abz-tftp.dt1.wifi.arista.cloud/tftp/misc/wifiagent/manifest.json`

Verified live on `10.86.88.174`: ZIP uploaded to `C:\Users\Pune-Lab\Desktop\wifiagent-5.4.0-windows.zip`, checksum matched, and all three required extracted files were present. The installer was not executed.

This step prepares the package only; it does not execute the installer, configure agent credentials, or create service/reboot tasks. The final script message recommends restarting the system/device to apply all changes; no automatic restart occurs.

## Reference implementation

The previous full setup is preserved as `setup_windows_client_full.py`, with its existing `Configure-WindowsClient.ps1` helper. The new `setup_windows_client.py` does not invoke either file. Later guide sections will be added incrementally.

## Local validation

```bash
python3 -m unittest discover -s . -p 'test_setup_windows_client.py'
```

Tests cover the controller interface, password validation, encoded PowerShell commands, SSH stream handling/timeouts, VNC greeting checks, continuation after skipping VNC, automatic-login credential transport/cleanup on success and failure, ICMP command length, and controller ping/error handling.
