#!/usr/bin/env python3
"""Configure macOS lab clients over SSH and report setup results."""
from __future__ import annotations

import argparse
import base64
import builtins
import codecs
import errno
import getpass
import hashlib
import io
import ipaddress
import json
import logging
import os
import platform
import plistlib
import posixpath
import re
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import time

try:
    import paramiko
except ImportError:
    sys.exit("Install the SSH dependency: python3 -m pip install paramiko")

# Editable lab credentials. Leave a password blank to receive a hidden prompt.
SSH_USERNAME = "pune-lab"
SSH_PASSWORD = "Arista1234"
# Password for built-in Screen Sharing's "VNC viewers may control screen" option.
VNC_PASSWORD = "Arista1234"
# None means use the SSH password. Set separately if sudo uses another password.
SUDO_PASSWORD = None
# None reuses the SSH account/password. Set these to use another local admin.
AUTO_LOGIN_USERNAME = None
AUTO_LOGIN_PASSWORD = None
SSH_PORT = 22
SSH_CONNECT_TIMEOUT = 15
SSH_BANNER_TIMEOUT = 60
SSH_AUTH_TIMEOUT = 30
LLDP_SETUP_TIMEOUT = 1800
UI_SETUP_TIMEOUT = 1800
INTERNET_INSTALL_NOTE = (
    '  [NOTE] Make sure the target Mac has a working internet connection '
    '(including access to GitHub) to install Homebrew and download packages.'
)
ITERM_PROFILE = Path(__file__).resolve().parent / "Default Customised.json"
WIFIAGENT_ARCHIVE = Path(__file__).resolve().parent / "wifiagent-5.5.0-darwin-arm64-macos26.zip"

HOMEBREW_SETUP_SCRIPT = r'''#!/bin/bash
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export LC_ALL=C
export NONINTERACTIVE=1 HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_ENV_HINTS=1
# NONINTERACTIVE controls install.sh, not brew install's dependency-plan prompt.
export HOMEBREW_NO_ASK=1
export HOMEBREW_NO_COLOR=1
IFS= read -r sudo_password
sudo_cmd() { printf '%s\n' "$sudo_password" | /usr/bin/sudo -S -p '' "$@"; }
[ "$(/usr/bin/id -u)" != 0 ] || { echo '  [PENDING] Homebrew must run as the SSH user, not root.'; exit 2; }
sudo_cmd -v
installer=''
trap '[ -z "$installer" ] || /bin/rm -f "$installer"' EXIT
case "$(/usr/bin/uname -m)" in
    arm64) brew=/opt/homebrew/bin/brew ;;
    x86_64) brew=/usr/local/bin/brew ;;
    *) echo '  [PENDING] Unsupported Mac architecture for Homebrew.'; exit 2 ;;
esac
if [ ! -x "$brew" ]; then
    echo '  Installing Homebrew using its official installer (this can take several minutes)...'
    installer=$(/usr/bin/mktemp /tmp/mac-homebrew-install.XXXXXXXX)
    /bin/chmod 600 "$installer"
    # A fresh client's first GitHub connection can time out. Retry only the
    # download; never execute a partial file or retry a partially run installer.
    download_status=0
    for attempt in 1 2 3; do
        echo "  Downloading Homebrew installer (attempt $attempt/3)..."
        if /usr/bin/curl --connect-timeout 30 --max-time 120 -fsSL \
            https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh -o "$installer"; then
            download_status=0
            break
        else
            download_status=$?
        fi
        if [ "$attempt" -lt 3 ]; then
            echo "  [INFO] Homebrew installer download failed (curl exit $download_status); retrying in 5 seconds..."
            /bin/sleep 5
        fi
    done
    if [ "$download_status" != 0 ]; then
        echo '  [ERROR] Could not download the Homebrew installer after 3 attempts. Check internet access to raw.githubusercontent.com on the target Mac.'
        exit "$download_status"
    fi
    /bin/bash "$installer"
    [ -x "$brew" ] || { echo '  [PENDING] Homebrew installation did not create the expected executable.'; exit 2; }
    echo '  [UPDATED] Homebrew: Installed'
else
    echo '  [OK] Homebrew: Already installed'
fi
"$brew" --version >/dev/null
eval "$("$brew" shellenv)"
# Persist the official shellenv setup for future SSH/login shells, once only.
case "${SHELL:-/bin/zsh}" in
    */zsh) profile="$HOME/.zprofile" ;;
    */bash) profile="$HOME/.bash_profile" ;;
    *) profile="$HOME/.profile" ;;
esac
shellenv_line="eval \"\$($brew shellenv)\""
if /usr/bin/grep -Fxq "$shellenv_line" "$profile" 2>/dev/null; then
    echo "  [OK] Homebrew environment: Configured in $profile"
else
    printf '\n%s\n' "$shellenv_line" >> "$profile"
    echo "  [UPDATED] Homebrew environment: Configured in $profile"
fi
'''

LLDP_SCRIPT = HOMEBREW_SETUP_SCRIPT + r'''echo '  Checking whether lldpd is installed (Homebrew may initialize its runtime)...'
if "$brew" list --formula --versions lldpd </dev/null; then
    echo '  [OK] lldpd: Already installed'
else
    echo '  Installing lldpd (this can take several minutes)...'
    "$brew" install lldpd </dev/null 2>&1 | /bin/cat
    "$brew" list --formula --versions lldpd >/dev/null
    echo '  [UPDATED] lldpd: Installed'
fi
daemon_dir=/Library/LaunchDaemons
refresh_service() {
    service_label=sh.brew.lldpd
    service_status=''
    boot_plist="$daemon_dir/$service_label.plist"
    for candidate in sh.brew.lldpd homebrew.mxcl.lldpd; do
        candidate_status=$(sudo_cmd /bin/launchctl print "system/$candidate" 2>/dev/null || true)
        if [ -f "$daemon_dir/$candidate.plist" ] || [ -n "$candidate_status" ]; then
            service_label="$candidate"
            service_status="$candidate_status"
            boot_plist="$daemon_dir/$candidate.plist"
            return
        fi
    done
}
is_disabled() {
    printf '%s\n' "$disabled_status" | /usr/bin/grep -F "\"$service_label\" =>" | \
        /usr/bin/grep -Eq '=> (true|disabled)'
}
refresh_service
disabled_status=$(sudo_cmd /bin/launchctl print-disabled system)
boot_disabled=0
if is_disabled; then
    boot_disabled=1
fi
service_changed=0
if [ ! -f "$boot_plist" ] || [ "$boot_disabled" = 1 ] || \
   ! printf '%s\n' "$service_status" | /usr/bin/grep -Eq '^[[:space:]]*state = running[[:space:]]*$'; then
    # Use a root LaunchDaemon so LLDP can access interfaces and start at boot.
    echo '  Starting lldpd as a system service...'
    if [ -n "$service_status" ]; then
        sudo_cmd "$brew" services restart lldpd
    else
        sudo_cmd "$brew" services start lldpd
    fi
    service_changed=1
fi
running=0
for attempt in 1 2 3 4 5; do
    refresh_service
    if printf '%s\n' "$service_status" | /usr/bin/grep -Eq '^[[:space:]]*state = running[[:space:]]*$'; then
        running=1
        break
    fi
    /bin/sleep 2
done
disabled_status=$(sudo_cmd /bin/launchctl print-disabled system)
if [ "$running" != 1 ] || [ ! -f "$boot_plist" ] || \
   is_disabled; then
    echo '  [PENDING] lldpd is not verified as running and enabled for boot.'
    exit 2
fi
lldp_prefix=$("$brew" --prefix lldpd)
if ! sudo_cmd "$lldp_prefix/sbin/lldpcli" show chassis >/dev/null; then
    echo '  [PENDING] lldpd is loaded but its local control socket did not respond.'
    exit 2
fi
label=OK; [ "$service_changed" = 0 ] || label=UPDATED
echo "  [$label] lldpd system service: Running (local daemon verified; configured for boot)"
echo '  [INFO] Neighbor visibility depends on the connected switch and LLDP configuration.'
'''

UI_SETUP_SCRIPT = HOMEBREW_SETUP_SCRIPT + r'''
profile_json=$1
preferences_script=$2
iterm=/Applications/iTerm.app
if [ ! -d "$iterm" ] && [ -d "$HOME/Applications/iTerm.app" ]; then
    iterm="$HOME/Applications/iTerm.app"
fi
if [ ! -d "$iterm" ]; then
    echo '  Installing iTerm2 using Homebrew...'
    "$brew" install --cask iterm2 </dev/null
fi
[ -d "$iterm" ] || { echo '  [PENDING] iTerm2 installation was not found.'; exit 2; }
echo "  [OK] iTerm2: Installed ($iterm)"
for app in '/System/Applications/Apps.app' '/System/Applications/System Settings.app' '/System/Applications/Notes.app' '/Applications/Safari.app'; do
    [ -d "$app" ] || { echo "  [PENDING] Required Dock application is missing: $app"; exit 2; }
done
# Register iTerm2 with LaunchServices for this account, without launching it.
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$iterm"
preferences_status=0
preferences_output=$(/usr/bin/osascript -l JavaScript "$preferences_script" "$profile_json" "$iterm" 2>&1) || preferences_status=$?
# Keep the change marker internal; retain all normal output and diagnostics.
printf '%s\n' "$preferences_output" | /usr/bin/sed '/^__MAC_SETUP_DOCK_CHANGED__=[01]$/d'
dock_changed=$(printf '%s\n' "$preferences_output" | /usr/bin/sed -n 's/^__MAC_SETUP_DOCK_CHANGED__=\([01]\)$/\1/p')
case "$dock_changed" in
    1)
        if /usr/bin/pgrep -u "$(/usr/bin/id -u)" -x Dock >/dev/null; then
            /usr/bin/killall -u "$(/usr/bin/id -un)" Dock
            echo '  [UPDATED] Dock refreshed.'
        else
            echo '  [INFO] Dock settings will appear at the next desktop login.'
        fi ;;
    0) echo '  [OK] Dock settings already match; no refresh needed.' ;;
    *)
        if [ "$preferences_status" = 0 ]; then
            echo '  [PENDING] Dock change status was not returned; no refresh performed.'
            preferences_status=2
        fi ;;
esac
if [ "$preferences_status" = 0 ]; then
    # Check once in a fresh process; leave any required approval to the user.
    terminal_handler=$(/usr/bin/osascript -l JavaScript "$preferences_script" --check-default-terminal) || preferences_status=2
    if [ "$preferences_status" = 0 ] && [ "$terminal_handler" = 'com.googlecode.iterm2' ]; then
        echo '  [OK] Default terminal: iTerm2 (LaunchServices verified for this account)'
    else
        echo "  [PENDING] Default terminal is still ${terminal_handler:-unavailable}; macOS confirmation has not been verified."
        echo '  [ACTION REQUIRED] On the TARGET Mac, when asked whether Unix Executable File documents should open with iTerm2 or Terminal, click Use "iTerm2".'
        echo '  The profile and Dock changes are saved. Setup will continue without waiting for this approval.'
        preferences_status=2
    fi
fi
exit "$preferences_status"
'''

UI_PREFERENCES_SCRIPT = r'''ObjC.import('Foundation');
ObjC.import('CoreServices');

function readPreference(prefs, key, fallback) {
    const value = ObjC.deepUnwrap(prefs.objectForKey($(key)));
    return value === undefined || value === null ? fallback : value;
}

function equalValue(left, right) {
    if (left === right) return true;
    if (left === null || right === null || typeof left !== 'object' || typeof right !== 'object') return false;
    if (Array.isArray(left) !== Array.isArray(right)) return false;
    const keys = Object.keys(left).sort();
    const otherKeys = Object.keys(right).sort();
    return keys.length === otherKeys.length && keys.every(function (key, index) {
        return key === otherKeys[index] && equalValue(left[key], right[key]);
    });
}

function profileMatches(actual, desired) {
    // iTerm2 can add its own fields; compare only settings supplied by the profile.
    return actual && Object.keys(desired).every(function (key) {
        return equalValue(actual[key], desired[key]);
    });
}

function dockPaths(tiles) {
    if (!Array.isArray(tiles)) return null;
    return tiles.map(function (tile) {
        const data = tile && tile['tile-data'];
        const file = data && data['file-data'];
        const value = file && file._CFURLString;
        if (!tile || tile['tile-type'] !== 'file-tile' || typeof value !== 'string') return null;
        // Ignore Dock-generated tile GUIDs, labels and other metadata.
        const url = value.indexOf('file:') === 0 ? $.NSURL.URLWithString($(value)) : $.NSURL.fileURLWithPath($(value));
        if (!url || !url.isFileURL) return null;
        const path = ObjC.unwrap(url.path);
        return typeof path === 'string' ? path.replace(/\/+$/, '') : null;
    });
}

function readDockBool(prefs, key) {
    const value = readPreference(prefs, key, null);
    if (typeof value === 'boolean') return value;
    if (value === 0 || value === 1) return Boolean(value);
    return null;
}

function defaultTerminalHandler() {
    // This C API returns CFStringRef. Cast it before unwrapping into JS text.
    const ref = $.LSCopyDefaultRoleHandlerForContentType($('public.unix-executable'), $.kLSRolesShell);
    const handler = ObjC.unwrap(ObjC.castRefToObject(ref));
    return typeof handler === 'string' ? handler.toLowerCase() : '';
}

function run(argv) {
    // Read-only mode: no profile, Dock, or default-handler changes.
    if (argv[0] === '--check-default-terminal') return defaultTerminalHandler();
    const data = $.NSString.stringWithContentsOfFileEncodingError($(argv[0]), $.NSUTF8StringEncoding, null);
    const profile = JSON.parse(ObjC.unwrap(data));
    const itermPath = argv[1];
    const home = ObjC.unwrap($.NSHomeDirectory());
    // The exported profile contains the author's home path. Adapt it to this user.
    profile['Working Directory'] = home;
    const prefs = $.NSUserDefaults.alloc.initWithSuiteName('com.googlecode.iterm2');
    if (readPreference(prefs, 'LoadPrefsFromCustomFolder', false)) {
        throw Error('iTerm2 loads preferences from a custom folder. Disable that option before applying this profile.');
    }
    const profiles = readPreference(prefs, 'New Bookmarks', []);
    if (!Array.isArray(profiles)) throw Error('Existing iTerm2 profiles could not be read safely.');
    const matching = profiles.filter(function (item) { return item.Guid === profile.Guid; });
    const profileChanged = matching.length !== 1 || !profileMatches(matching[0], profile);
    const defaultChanged = readPreference(prefs, 'Default Bookmark Guid', '') !== profile.Guid;
    if (profileChanged) {
        // Preserve other profiles and the matching profile's unmanaged fields/order.
        const retained = [];
        let found = false;
        profiles.forEach(function (item) {
            if (item.Guid !== profile.Guid) retained.push(item);
            else if (!found) {
                retained.push(Object.assign({}, item, profile));
                found = true;
            }
        });
        if (!found) retained.push(profile);
        prefs.setObjectForKey($(retained), $('New Bookmarks'));
    }
    if (defaultChanged) prefs.setObjectForKey($(profile.Guid), $('Default Bookmark Guid'));
    // JXA exposes this zero-argument Objective-C method as a property.
    if ((profileChanged || defaultChanged) && !prefs.synchronize) {
        throw Error('iTerm2 profile preferences could not be saved.');
    }
    const savedProfiles = readPreference(prefs, 'New Bookmarks', []);
    const saved = Array.isArray(savedProfiles) ? savedProfiles.filter(function (item) { return item.Guid === profile.Guid; }) : [];
    if (saved.length !== 1 || !profileMatches(saved[0], profile) || readPreference(prefs, 'Default Bookmark Guid', '') !== profile.Guid) {
        throw Error('iTerm2 default profile could not be verified.');
    }
    console.log('  [' + (profileChanged || defaultChanged ? 'UPDATED' : 'OK') + '] iTerm2 default profile: ' + profile.Name);

    // Recent macOS versions expose Safari through a symlink. Pin the real app
    // bundle so the Dock does not display a shortcut-arrow badge.
    const safariPath = ObjC.unwrap($.NSURL.fileURLWithPath($('/Applications/Safari.app')).URLByResolvingSymlinksInPath.path);
    const paths = ['/System/Applications/Apps.app', '/System/Applications/System Settings.app',
                   '/System/Applications/Notes.app', safariPath, itermPath];
    const tiles = paths.map(function (path) {
        return {'tile-type': 'file-tile', 'tile-data': {'file-data': {
            '_CFURLString': ObjC.unwrap($.NSURL.fileURLWithPath($(path)).absoluteString),
            '_CFURLStringType': 15}}};
    });
    const dock = $.NSUserDefaults.alloc.initWithSuiteName('com.apple.dock');
    let dockChanged = false;
    try {
        const pinsChanged = !equalValue(dockPaths(readPreference(dock, 'persistent-apps', [])), paths);
        const othersChanged = !equalValue(readPreference(dock, 'persistent-others', []), []);
        if (pinsChanged) {
            dock.setObjectForKey($(tiles), $('persistent-apps'));
            dockChanged = true;
        }
        if (othersChanged) {
            dock.setObjectForKey($([]), $('persistent-others'));
            dockChanged = true;
        }
        const settings = [
            ['show-recents', true, 'Show recent applications in Dock: True'],
            ['minimize-to-application', false, 'Minimize windows into application icon: False'],
            ['mru-spaces', false, 'Automatically rearrange Spaces based on most recent use: False'],
            ['expose-group-apps', false, 'Group windows by application: False']
        ];
        const changes = settings.map(function (setting) {
            const changed = readDockBool(dock, setting[0]) !== setting[1];
            if (changed) {
                dock.setBoolForKey(setting[1], $(setting[0]));
                dockChanged = true;
            }
            return changed;
        });
        if (dockChanged && !dock.synchronize) throw Error('Dock preferences could not be saved.');
        if (!equalValue(dockPaths(readPreference(dock, 'persistent-apps', [])), paths) ||
                !equalValue(readPreference(dock, 'persistent-others', []), [])) {
            throw Error('Dock pins could not be verified.');
        }
        settings.forEach(function (setting, index) {
            if (readDockBool(dock, setting[0]) !== setting[1]) throw Error('Dock preference could not be verified: ' + setting[0]);
        });
        console.log('  [' + (pinsChanged || othersChanged ? 'UPDATED' : 'OK') + '] Dock pins: Finder, Apps, System Settings, Notes, Safari, iTerm2');
        settings.forEach(function (setting, index) {
            console.log('  [' + (changes[index] ? 'UPDATED' : 'OK') + '] ' + setting[2]);
        });
    } finally {
        // Emit even if a later verification/default-terminal request fails.
        console.log('__MAC_SETUP_DOCK_CHANGED__=' + (dockChanged ? '1' : '0'));
    }
    console.log('  [INFO] Finder and Trash are managed by macOS; other running apps may still appear.');

    const bundle = $('com.googlecode.iterm2');
    const uti = $('public.unix-executable');
    if (defaultTerminalHandler() !== 'com.googlecode.iterm2') {
        console.log('  [INFO] Requesting iTerm2 as default terminal. macOS may ask for confirmation on the target Mac.');
        const status = $.LSSetDefaultRoleHandlerForContentType(uti, $.kLSRolesShell, bundle);
        if (status !== 0) {
            throw Error('Default-terminal change request failed (LaunchServices status ' + status + ').');
        }
    }
    if (profileChanged || defaultChanged) {
        console.log('  [INFO] Existing iTerm2 windows may need an app restart to load the new default profile.');
    }
}
'''

REMOTE_SCRIPT = r'''#!/bin/bash
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
[ "$(uname -s)" = Darwin ] || { echo 'ERROR: Target is not macOS.'; exit 1; }

# Do not activate Apple Remote Desktop / Remote Management: this increment
# configures the native Screen Sharing service only.
if launchctl print system/com.apple.RemoteDesktop.agent >/dev/null 2>&1; then
    echo 'ERROR: Remote Management is loaded. Disable it in Sharing before using Screen Sharing.'
    exit 1
fi

# Inspect all requested settings before changing any Screen Sharing configuration.
prefs=/Library/Preferences/com.apple.RemoteManagement
password_file=/Library/Preferences/com.apple.VNCSettings.txt
expected_password='__VNC_PASSWORD_HEX__'
all_users=1
vnc_enabled=1
password_matches=1
password_permissions=1
console_access=1
service_enabled=1
service_loaded=1
if dscl . -read /Groups/com.apple.access_screensharing >/dev/null 2>&1; then all_users=0; fi
if [ "$(defaults read "$prefs" VNCLegacyConnectionsEnabled 2>/dev/null || true)" != 1 ]; then vnc_enabled=0; fi
if [ ! -f "$password_file" ] || [ "$(tr -d '\r\n' < "$password_file" | tr '[:lower:]' '[:upper:]')" != "$expected_password" ]; then
    password_matches=0
fi
if [ "$(stat -f '%u:%g:%Lp' "$password_file" 2>/dev/null || true)" != '0:0:600' ]; then password_permissions=0; fi
if [ "$(defaults read "$prefs" VNCAlwaysStartOnConsole 2>/dev/null || true)" != 1 ]; then console_access=0; fi
service_overrides=$(launchctl print-disabled system)
if printf '%s' "$service_overrides" | grep -Fq '"com.apple.screensharing" => disabled'; then service_enabled=0; fi
if ! launchctl print system/com.apple.screensharing >/dev/null 2>&1; then service_loaded=0; fi
changed=0

# Absence of the restriction group selects "All users" in System Settings.
if [ "$all_users" = 0 ]; then
    dseditgroup -o delete com.apple.access_screensharing
    if dscl . -read /Groups/com.apple.access_screensharing >/dev/null 2>&1; then
        echo '  [ERROR] Could not select All users'; exit 1
    fi
    echo '  [UPDATED] Allow access for: All users'
    changed=1
else
    echo '  [OK] Allow access for: All users (already configured)'
fi

if [ "$vnc_enabled" = 0 ]; then
    kickstart=/System/Library/CoreServices/RemoteManagement/ARDAgent.app/Contents/Resources/kickstart
    "$kickstart" -configure -clientopts -setvnclegacy -vnclegacy yes >/dev/null
    [ "$(defaults read "$prefs" VNCLegacyConnectionsEnabled)" = 1 ] || {
        echo '  [ERROR] Could not enable VNC password access'; exit 1;
    }
    echo '  [UPDATED] VNC viewers may control screen with password: Enabled'
    changed=1
else
    echo '  [OK] VNC viewers may control screen with password: Enabled (already configured)'
fi

if [ "$password_matches" = 0 ]; then
    umask 077
    printf '%s\n' "$expected_password" > "$password_file"
    [ "$(tr -d '\r\n' < "$password_file")" = "$expected_password" ] || {
        echo '  [ERROR] VNC password file verification failed'; exit 1;
    }
    echo '  [UPDATED] VNC password: Configured'
    changed=1
else
    echo '  [OK] VNC password: Matches configured value'
fi
if [ "$password_matches" = 0 ] || [ "$password_permissions" = 0 ]; then
    chown root:wheel "$password_file"
    chmod 600 "$password_file"
    changed=1
fi
if [ "$console_access" = 0 ]; then
    defaults write "$prefs" VNCAlwaysStartOnConsole -bool true
    [ "$(defaults read "$prefs" VNCAlwaysStartOnConsole)" = 1 ]
    changed=1
fi

# Enable/register only if missing. Never stop, unload, restart, or automate the GUI.
if [ "$service_enabled" = 0 ] || [ "$service_loaded" = 0 ]; then
    launchctl enable system/com.apple.screensharing
    if [ "$service_loaded" = 0 ]; then
        launchctl bootstrap system /System/Library/LaunchDaemons/com.apple.screensharing.plist
    fi
    launchctl print system/com.apple.screensharing >/dev/null
    echo '  [UPDATED] Screen Sharing service: Enabled and registered'
    changed=1
else
    echo '  [OK] Screen Sharing service: Already enabled and registered'
fi
if [ "$changed" = 0 ]; then
    echo '  Already configured; no Screen Sharing settings changed.'
else
    echo '  Missing or different Screen Sharing settings applied. No service restart performed.'
fi
'''


AUTO_LOGIN_SCRIPT = r'''#!/bin/bash
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export LC_ALL=C
credentials=$1
user=$(plutil -extract Username raw -o - "$credentials")
login_prefs=/Library/Preferences/com.apple.loginwindow
password_file=/etc/kcpassword
expected_password='__AUTOLOGIN_PASSWORD_B64__'
expected_prefix='__AUTOLOGIN_PASSWORD_PREFIX_B64__'
prefix_length=__AUTOLOGIN_PREFIX_LENGTH__

# Require a local administrator, as specified by the configuration guide.
if ! dscl . -read "/Users/$user" UniqueID >/dev/null 2>&1; then
    echo "  [ERROR] Automatic login requires an existing local account: $user"; exit 1
fi
uid=$(id -u "$user")
if [ "$uid" -lt 501 ] || ! dseditgroup -o checkmember -m "$user" admin | grep -q '^yes '; then
    echo "  [ERROR] Automatic login account must be a regular local administrator: $user"; exit 1
fi

# Honor managed login policies; do not remove or override their restrictions.
for domain in '/Library/Managed Preferences/com.apple.loginwindow' "/Library/Managed Preferences/$user/com.apple.loginwindow" "$login_prefs"; do
    for key in com.apple.login.mcx.DisableAutoLoginClient DisableAutoLoginClient DisableAutoLogin; do
        policy=$(defaults read "$domain" "$key" 2>/dev/null || true)
        case "$policy" in
            1|true|TRUE|YES)
                echo '  [PENDING] Automatic login is disabled by a login policy. No login settings changed.'
                exit 2 ;;
        esac
    done
done

filevault=$(fdesetup status 2>&1 || true)
case "$filevault" in
    'FileVault is Off.') echo '  [OK] FileVault: Off' ;;
    *'Decryption in progress'*)
        echo '  [PENDING] FileVault is decrypting. Rerun after decryption finishes.'; exit 2 ;;
    *'FileVault is On.'*|*'Encryption in progress'*)
        echo '  FileVault is enabled; disabling it as required for automatic login...'
        if ! fdesetup disable -inputplist < "$credentials"; then
            echo '  [ERROR] FileVault could not be disabled. Check the account secure token and management policy.'
            exit 1
        fi
        filevault=$(fdesetup status 2>&1 || true)
        if [ "$filevault" != 'FileVault is Off.' ]; then
            echo '  [PENDING] FileVault is not fully off yet. Rerun when decryption finishes.'
            exit 2
        fi
        echo '  [UPDATED] FileVault: Off' ;;
    *)
        echo "  [ERROR] Could not establish FileVault state: $filevault"; exit 1 ;;
esac

# Compare the meaningful bytes only: some macOS-written credential files have
# random padding after the NUL terminator. Never print the stored credential.
stored_prefix=''
if [ -f "$password_file" ]; then
    stored_prefix=$(dd if="$password_file" bs=1 count="$prefix_length" 2>/dev/null | base64 | tr -d '\r\n')
fi
changed=0
if [ "$stored_prefix" != "$expected_prefix" ]; then
    temporary=$(mktemp /etc/.mac-client-kcpassword.XXXXXXXX)
    trap 'if [ -n "$temporary" ]; then rm -f "$temporary"; fi' EXIT
    printf '%s' "$expected_password" | base64 -D > "$temporary"
    chown root:wheel "$temporary"
    chmod 600 "$temporary"
    mv -f "$temporary" "$password_file"
    temporary=''
    changed=1
fi
if [ "$(stat -f '%u:%g:%Lp' "$password_file")" != '0:0:600' ]; then
    chown root:wheel "$password_file"
    chmod 600 "$password_file"
    changed=1
fi
if [ "$(defaults read "$login_prefs" autoLoginUser 2>/dev/null || true)" != "$user" ]; then
    defaults write "$login_prefs" autoLoginUser -string "$user"
    changed=1
fi
if [ "$(defaults read "$login_prefs" autoLoginUserUID 2>/dev/null || true)" != "$uid" ]; then
    defaults write "$login_prefs" autoLoginUserUID -int "$uid"
    changed=1
fi

# Read back every setting; sysadminctl alone can return 0 while logging errors.
[ "$(defaults read "$login_prefs" autoLoginUser)" = "$user" ]
[ "$(defaults read "$login_prefs" autoLoginUserUID)" = "$uid" ]
[ "$(stat -f '%u:%g:%Lp' "$password_file")" = '0:0:600' ]
[ "$(dd if="$password_file" bs=1 count="$prefix_length" 2>/dev/null | base64 | tr -d '\r\n')" = "$expected_prefix" ]
status=$(sysadminctl -autologin status 2>&1 || true)
if ! printf '%s' "$status" | grep -Fq "Automatic login user: $user"; then
    echo '  [PENDING] Settings saved, but macOS did not confirm automatic login:'
    printf '  %s\n' "$status"
    exit 2
fi
if [ "$changed" = 0 ]; then
    echo "  [OK] Automatic login: Already configured for $user"
else
    echo "  [UPDATED] Automatic login: Enabled for $user"
fi
echo '  [OK] Verified login preference, stored credential, file permissions, and macOS status.'
echo '  [PENDING] Verify automatic desktop login after your next reboot. No reboot performed.'
'''


ICMP_SCRIPT = r'''set -euo pipefail
export LC_ALL=C
firewall=/usr/libexec/ApplicationFirewall/socketfilterfw
state=$("$firewall" --getglobalstate)
case "$state" in
    *'State = 0'*)
        echo '  [OK] macOS application firewall: Already off' ;;
    *'State = 1'*)
        "$firewall" --setglobalstate off >/dev/null
        state=$("$firewall" --getglobalstate)
        case "$state" in
            *'State = 0'*) echo '  [UPDATED] macOS application firewall: Off (per section 3.4)' ;;
            *) echo '  [PENDING] Firewall did not remain off; check management policy.'; exit 2 ;;
        esac ;;
    *) echo "  [PENDING] Could not determine firewall state: $state"; exit 2 ;;
esac
'''

POWER_SCRIPT = r'''set -euo pipefail
export LC_ALL=C
pmset=/usr/bin/pmset
settings=$("$pmset" -g custom)
value() {
    printf '%s\n' "$settings" | /usr/bin/awk -v profile="$1" -v key="$2" '
        /^[^ \t].*:$/ { active = ($0 == profile ":") }
        active && $1 == key { print $2 }
    '
}
has_profile() {
    printf '%s\n' "$settings" | /usr/bin/grep -Fxq "$1:"
}
pending=0
if ! has_profile 'AC Power'; then
    echo '  [PENDING] Could not identify the power adapter profile; no settings changed.'
    exit 2
fi
battery_changed=0
ac_changed=0
ac_display_changed=0
if has_profile 'Battery Power'; then
    battery_display=$(value 'Battery Power' displaysleep)
    case "$battery_display" in
        ''|*[!0-9]*)
            echo '  [PENDING] Battery display timeout could not be read; left unchanged.'
            pending=2 ;;
        5) ;;
        *) "$pmset" -b displaysleep 5; battery_changed=1 ;;
    esac
fi
ac_display=$(value 'AC Power' displaysleep)
case "$ac_display" in
    ''|*[!0-9]*)
        echo '  [PENDING] Power adapter display timeout could not be read; left unchanged.'
        pending=2 ;;
    5) ;;
    *) "$pmset" -c displaysleep 5; ac_display_changed=1 ;;
esac
ac_sleep=$(value 'AC Power' sleep)
case "$ac_sleep" in
    ''|*[!0-9]*)
        echo '  [PENDING] Power adapter sleep timeout could not be read; left unchanged.'
        pending=2 ;;
    0) ;;
    *) "$pmset" -c sleep 0; ac_changed=1 ;;
esac

# Read the stored profiles again: managed settings may reject/override a write.
settings=$("$pmset" -g custom)
if [ "${battery_display+x}" = x ]; then
    if [ "$(value 'Battery Power' displaysleep)" = 5 ]; then
        label=OK; [ "$battery_changed" = 0 ] || label=UPDATED
        echo "  [$label] Turn display off on battery when inactive: 5 minutes"
    else
        echo '  [PENDING] Battery display timeout is not verified as 5 minutes.'
        pending=2
    fi
else
    echo '  [INFO] Battery display timeout: Not applicable (no battery profile)'
fi
if [ "$(value 'AC Power' displaysleep)" = 5 ]; then
    label=OK; [ "$ac_display_changed" = 0 ] || label=UPDATED
    echo "  [$label] Turn display off when inactive (power adapter): 5 minutes"
else
    echo '  [PENDING] Power adapter display timeout is not verified as 5 minutes.'
    pending=2
fi
if [ "$(value 'AC Power' sleep)" = 0 ]; then
    label=OK; [ "$ac_changed" = 0 ] || label=UPDATED
    echo "  [$label] Prevent automatic sleeping when display is off (power adapter): Enabled"
else
    echo '  [PENDING] Prevent automatic sleeping on power adapter is not verified.'
    pending=2
fi

# Newer Apple silicon identifiers are generic (for example, Mac16,x), so
# hw.model alone cannot distinguish a Mac mini from other Mac families.
model_id=$(/usr/sbin/sysctl -n hw.model 2>/dev/null || true)
case "$model_id" in
    Macmini*) model_name='Mac mini' ;;
    *) model_name=$(/usr/sbin/system_profiler -timeout 15 SPHardwareDataType -json 2>/dev/null | \
        /usr/bin/plutil -extract SPHardwareDataType.0.machine_name raw -o - - 2>/dev/null || true) ;;
esac
if [ "$model_name" = 'Mac mini' ]; then
    echo "  [INFO] Device: Mac mini ($model_id)"
    if capabilities=$("$pmset" -g cap); then
        # A missing capability must not result in writing unsupported settings.
        # Older Mac minis may expose only restart-after-power-failure.
        if ! printf '%s\n' "$capabilities" | /usr/bin/grep -Eq '^[[:space:]]*autorestartatconnect[[:space:]]*$'; then
            echo '  [SKIPPED] Start up when power is connected: Always is not supported by this Mac mini.'
        elif ! printf '%s\n' "$capabilities" | /usr/bin/grep -Eq '^[[:space:]]*autorestart[[:space:]]*$'; then
            echo '  [PENDING] Power-failure restart support could not be verified; startup settings left unchanged.'
            pending=2
        else
            startup_changed=0
            startup_write_ok=1
            if [ "$(value 'AC Power' autorestartatconnect)" != 1 ] || \
               [ "$(value 'AC Power' autorestart)" != 1 ]; then
                # Always includes a new power connection, not just recovery
                # after a power failure while the Mac was already running.
                if "$pmset" -c autorestart 1 autorestartatconnect 1; then
                    startup_changed=1
                else
                    startup_write_ok=0
                fi
            fi
            settings=$("$pmset" -g custom)
            if [ "$startup_write_ok" = 1 ] && \
               [ "$(value 'AC Power' autorestartatconnect)" = 1 ] && \
               [ "$(value 'AC Power' autorestart)" = 1 ]; then
                label=OK; [ "$startup_changed" = 0 ] || label=UPDATED
                echo "  [$label] Start up when power is connected (Mac mini): Always (verified)"
            else
                echo '  [PENDING] Start up when power is connected: Always could not be verified.'
                pending=2
            fi
        fi
    else
        echo '  [PENDING] Could not read Mac mini startup capabilities; startup settings left unchanged.'
        pending=2
    fi
elif [ -n "$model_name" ]; then
    echo "  [SKIPPED] Start up when power is connected: Mac mini only (device: $model_name)."
else
    echo '  [PENDING] Could not identify the Mac model; startup settings left unchanged.'
    pending=2
fi
exit "$pending"
'''


SCREEN_LOCK_DISABLE_SCRIPT = r'''
# The password arrives over SSH stdin, never through argv or the environment.
log_user 0
set timeout 20
if {[gets stdin password] < 0} { exit 2 }
spawn -noecho /usr/sbin/sysadminctl -screenLock off -password -
expect {
    -nocase -re {password[^:\r\n]*:} {
        send -- "$password\r"
        unset password
    }
    timeout { exit 2 }
    eof { exit 2 }
}
expect {
    timeout { exit 2 }
    eof {
        set result [wait]
        if {[lindex $result 2] != 0} { exit 2 }
        exit [lindex $result 3]
    }
}
'''


AUTO_UPDATE_SCRIPT = r'''set -euo pipefail
export LC_ALL=C
defaults=/usr/bin/defaults
pending=0
enable_setting() {
    domain="$1"; key="$2"; label="$3"
    prefs="/Library/Preferences/$domain"
    managed="/Library/Managed Preferences/$domain"
    # A missing key is normal. An unreadable existing domain must not be overwritten.
    for source in "$prefs" "$managed"; do
        if [ -e "$source.plist" ] && ! "$defaults" read "$source" >/dev/null 2>&1; then
            echo "  [PENDING] $label: Existing preferences could not be read."
            pending=2
            return
        fi
    done
    if [ -e "$managed.plist" ]; then
        if policy=$("$defaults" read "$managed" "$key" 2>/dev/null); then
            if [ "$policy" = 1 ]; then
                echo "  [OK] $label: Enabled by management"
            else
                echo "  [PENDING] $label: Disabled by management; policy left unchanged."
                pending=2
            fi
            return
        fi
    fi
    current=$("$defaults" read "$prefs" "$key" 2>/dev/null || true)
    label_state=OK
    if [ "$current" != 1 ]; then
        if ! "$defaults" write "$prefs" "$key" -bool true; then
            echo "  [PENDING] $label: Could not save preference."
            pending=2
            return
        fi
        label_state=UPDATED
    fi
    if [ "$("$defaults" read "$prefs" "$key" 2>/dev/null || true)" = 1 ]; then
        echo "  [$label_state] $label: Enabled (preference verified)"
    else
        echo "  [PENDING] $label: Preference did not match on readback."
        pending=2
    fi
}
enable_setting com.apple.SoftwareUpdate AutomaticCheckEnabled 'Check for updates automatically'
enable_setting com.apple.SoftwareUpdate AutomaticDownload 'Download updates automatically'
enable_setting com.apple.SoftwareUpdate AutomaticallyInstallMacOSUpdates 'Install macOS updates automatically'
enable_setting com.apple.SoftwareUpdate CriticalUpdateInstall 'Install security updates automatically'
enable_setting com.apple.SoftwareUpdate ConfigDataInstall 'Install system data files automatically'
enable_setting com.apple.commerce AutoUpdate 'Install App Store app updates automatically'
echo '  [INFO] No update installation or reboot was requested by this script.'
exit "$pending"
'''


# Read only: require all per-host locationd preferences to agree. Missing or
# conflicting values are UNKNOWN rather than guessing that Location is Off.
LOCATION_STATUS_SCRIPT = r'''set -euo pipefail
shopt -s nullglob
files=(/var/db/locationd/Library/Preferences/ByHost/com.apple.locationd.*.plist)
shopt -u nullglob
if [ "${#files[@]}" -eq 0 ]; then echo LOCATION_SERVICES=UNKNOWN; exit 2; fi
state=''
for file in "${files[@]}"; do
    value=$(/usr/libexec/PlistBuddy -c 'Print :LocationServicesEnabled' "$file" 2>/dev/null || true)
    case "$value" in true|false) ;; *) echo LOCATION_SERVICES=UNKNOWN; exit 2 ;; esac
    if [ -z "$state" ]; then state=$value
    elif [ "$state" != "$value" ]; then echo LOCATION_SERVICES=UNKNOWN; exit 2
    fi
done
if [ "$state" = true ]; then echo LOCATION_SERVICES=ON; else echo LOCATION_SERVICES=OFF; fi
'''
LOCATION_COMMAND = "/usr/bin/sudo -S -p '' /bin/bash -c " + shlex.quote(LOCATION_STATUS_SCRIPT)


def probe_ping(ip):
    """Return (True/False for response, None if the local check is unavailable)."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return None, "Ping verification requires a literal client IP address"
    system = platform.system()
    if system == "Windows":
        command = ["ping", "-n", "3", "-w", "1000", ip]
    elif system == "Darwin" and address.version == 6:
        command = ["ping6", "-n", "-c", "3", ip]
    else:
        command = ["ping"] + (["-6"] if address.version == 6 else []) + ["-n", "-c", "3", ip]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=8)
    except subprocess.TimeoutExpired:
        return False, "No ping response within 8 seconds"
    except OSError as exc:
        return None, f"Local ping check unavailable: {exc}"
    if result.returncode == 0:
        return True, "Ping response verified from this controller"
    diagnostic = (result.stderr or result.stdout).strip()
    if any(text in diagnostic.lower() for text in ("operation not permitted", "permission denied")):
        return None, "Local operating system denied permission to run ping"
    return False, "No ping response from this controller"


def configure_icmp(ssh, sudo_password, ip):
    """Follow 3.4: leave working ping alone; check/disable the firewall if blocked."""
    print("\n3.4. Enable ICMP (Ping Response)", flush=True)
    print("  Checking ping response from this controller...", flush=True)
    reachable, detail = probe_ping(ip)
    if reachable:
        print("  [OK] Ping response: Verified (no changes needed)")
        return False
    if reachable is None:
        print(f"  [PENDING] {detail}. Firewall was not changed.")
        return True
    print("  No ping reply; checking the macOS application firewall...", flush=True)
    try:
        status, _ = run(ssh, "/usr/bin/sudo -S -p '' /bin/bash -c " + shlex.quote(ICMP_SCRIPT),
                        sudo_password + "\n", timeout=30, stream=True)
    except (OSError, paramiko.SSHException) as exc:
        print(f"  [PENDING] Firewall check failed: {exc}")
        return True
    if status:
        print("  [PENDING] Could not finish firewall configuration; ping is not verified.")
        return True
    print("  Rechecking ping response...", flush=True)
    reachable, detail = probe_ping(ip)
    if reachable:
        print("  [OK] Ping response: Verified")
        return False
    print(f"  [PENDING] {detail}. Check network/ICMP filtering and packet-filter rules.")
    return True


def show_location_instructions(ssh, sudo_password):
    print("\n3.5. Location Services", flush=True)
    try:
        status, output = run(ssh, LOCATION_COMMAND, sudo_password + "\n", timeout=20)
        states = {line.strip() for line in output.splitlines() if line.strip().startswith("LOCATION_SERVICES=")}
        if status == 0 and states in ({"LOCATION_SERVICES=ON"}, {"LOCATION_SERVICES=OFF"}):
            state = next(iter(states)).split("=", 1)[1]
            print(f"  [INFO] Current Location Services: {state} (locationd preferences; no changes made)")
        else:
            print("  [INFO] Current Location Services: UNKNOWN (preferences missing, unreadable or conflicting)")
    except (OSError, paramiko.SSHException) as exc:
        print(f"  [INFO] Current Location Services: UNKNOWN ({exc})")
    print("  [MANUAL] Turn Location Services on or off as needed on the target Mac:")
    print("  System Settings > Privacy & Security > Location Services")


def configure_screen_lock(ssh, login_password):
    """Set and verify the SSH account's screen-lock setting through sysadminctl."""
    label = 'Require password after screen saver begins or display is turned off'
    status_command = 'LC_ALL=C /usr/sbin/sysadminctl -screenLock status 2>&1'
    try:
        status, output = run(ssh, status_command, timeout=15)
        if status == 0 and 'screenLock is off' in output:
            print(f'  [OK] {label}: Never')
            return False
        if status or 'screenLock delay is ' not in output:
            raise ValueError('The current screen-lock setting could not be read.')
        if not login_password or any(char in login_password for char in '\r\n\0'):
            raise ValueError('A valid SSH account password is required to change this setting.')
        # Expect waits for sysadminctl's password prompt. The outer SSH PTY has
        # echo disabled before the account password is sent to Expect's stdin.
        command = ('/bin/test -x /usr/bin/expect && /usr/bin/expect -c '
                   + shlex.quote(SCREEN_LOCK_DISABLE_SCRIPT))
        change_status, _ = run(ssh, command, login_password + '\n', timeout=50,
                               private_pty=True)
        status, output = run(ssh, status_command, timeout=15)
        if status == 0 and 'screenLock is off' in output:
            print(f'  [UPDATED] {label}: Never (sysadminctl verified for the SSH account)')
            return False
        raise ValueError(f'Screen-lock change could not be verified (command exit code {change_status}).')
    except (OSError, paramiko.SSHException, RuntimeError, ValueError) as exc:
        print(f'  [PENDING] {label}: Never could not be verified. {exc}')
        print('  [MANUAL] On the target Mac: System Settings > Lock Screen >')
        print('  Require password after screen saver begins or display is turned off > Never.')
        return True


def configure_power_settings(ssh, sudo_password, login_password):
    print("\n3.6. Power Settings Configuration", flush=True)
    print("  Checking power profiles; applying changes only if needed...", flush=True)
    try:
        status, _ = run(
            ssh, "/usr/bin/sudo -S -p '' /bin/bash -c " + shlex.quote(POWER_SCRIPT),
            sudo_password + "\n", timeout=60, stream=True,
        )
    except (OSError, paramiko.SSHException) as exc:
        print(f"  [PENDING] Power settings could not be verified: {exc}")
        return True
    if status:
        print("  [PENDING] Power configuration is incomplete; review the output above.")
    lock_pending = configure_screen_lock(ssh, login_password)
    return status != 0 or lock_pending


def configure_ui_cleanup(ssh, sudo_password, remote_paths):
    print("\n3.8. Remove Extra Apps from Dock & Install iTerm2", flush=True)
    print("  [NOTE] Remove Login Items as needed (manual step).")
    print(INTERNET_INSTALL_NOTE, flush=True)
    while True:
        try:
            choice = input("  Install iTerm2 and organize the Dock? [y/N]: ").strip().lower()
        except EOFError:
            choice = "n"
        if choice in ("", "n", "no"):
            print("  [SKIPPED] iTerm2 and Dock setup skipped.")
            return False
        if choice in ("y", "yes"):
            break
        print("  Please enter yes or no.")
    try:
        profile = json.loads(ITERM_PROFILE.read_text())
        if not isinstance(profile, dict) or not all(
            isinstance(profile.get(key), str) and profile[key].strip() for key in ("Guid", "Name")
        ):
            raise ValueError("The iTerm2 profile must contain nonempty Guid and Name strings")
        print(f"  [INFO] Account: {SSH_USERNAME}; profile: {profile['Name']}", flush=True)
        with ssh.open_sftp() as sftp:
            sftp.get_channel().settimeout(30)
            profile_path = upload_private_file(ssh, sftp, json.dumps(profile).encode(), remote_paths)
            preferences_path = upload_private_file(ssh, sftp, UI_PREFERENCES_SCRIPT.encode(), remote_paths)
            setup_path = upload_private_file(ssh, sftp, UI_SETUP_SCRIPT.encode(), remote_paths)
        command = "/bin/bash " + " ".join(shlex.quote(path) for path in (
            setup_path, profile_path, preferences_path,
        ))
        status, _ = run(
            ssh, command, sudo_password + "\n", timeout=UI_SETUP_TIMEOUT,
            stream=True, private_pty=True,
        )
        if status == 2:
            print("  [PENDING] Section 3.8 has a remaining manual step; review the instructions above.")
        elif status:
            print("  [PENDING] iTerm2 or Dock setup is incomplete; review the output above.")
        return status != 0
    except (OSError, paramiko.SSHException, EOFError, RuntimeError, ValueError) as exc:
        print(f"  [PENDING] iTerm2 or Dock setup could not complete: {exc}")
        return True


def parse_service_order(output):
    """Read native service names and hardware ports, including renamed services."""
    services = []
    for line in output.splitlines():
        entry = re.fullmatch(r'\((\d+|\*)\) (.+)', line.strip())
        if entry:
            name = entry[2]
            disabled = entry[1] == '*' or name.startswith('*')
            if name.startswith('*'):
                name = name[1:]
            services.append((name, disabled, None))
        elif line.strip().startswith('(Hardware Port:'):
            hardware = re.fullmatch(r'\(Hardware Port: (.+), Device: ([^,)]+)\)', line.strip())
            if not hardware or not services or services[-1][2] is not None:
                raise ValueError('Unrecognized network service details')
            name, disabled, _ = services[-1]
            services[-1] = (name, disabled, hardware[1])
    names = [service[0] for service in services]
    if not services or len(set(names)) != len(names) or any(port is None for _, _, port in services):
        raise ValueError('Incomplete or ambiguous network service order')
    return services


def configure_wifi_priority(ssh, sudo_password):
    print("\n3.7. Prioritize Wi-Fi Over Ethernet", flush=True)
    command = '/usr/sbin/networksetup -listnetworkserviceorder'
    try:
        status, output = run(ssh, 'LC_ALL=C ' + command, timeout=30)
        if status:
            raise ValueError('Could not read network service order')
        services = parse_service_order(output)
        wifi = [name for name, disabled, port in services
                if not disabled and port in ('Wi-Fi', 'AirPort')]
        if not wifi:
            print('  [PENDING] No enabled Wi-Fi network service found; order left unchanged.')
            return True
        current = [name for name, _, _ in services]
        desired = wifi + [name for name in current if name not in wifi]
        if current == desired:
            print('  [OK] Wi-Fi has highest network service priority (already configured)')
        else:
            print('  Moving Wi-Fi before other services; SSH may briefly disconnect...', flush=True)
            status, _ = run(
                ssh, "/usr/bin/sudo -S -p '' /usr/sbin/networksetup -ordernetworkservices "
                + ' '.join(shlex.quote(name) for name in desired),
                sudo_password + '\n', timeout=30,
            )
            if status:
                raise ValueError('macOS did not accept the requested service order')
            status, output = run(ssh, 'LC_ALL=C ' + command, timeout=30)
            if status or parse_service_order(output) != sorted(
                services, key=lambda service: desired.index(service[0])
            ):
                raise ValueError('Network service order did not match on readback')
            print('  [UPDATED] Wi-Fi has highest network service priority (verified)')
        print('  Service order: ' + ' > '.join(desired))
        print('  [INFO] This sets service preference; route/VPN rules can still select another interface.')
        return False
    except (OSError, paramiko.SSHException, EOFError, ValueError) as exc:
        print(f'  [PENDING] Wi-Fi priority could not be verified: {exc}')
        print('  Reconnect and rerun if the network change interrupted SSH.')
        return True


def read_client_names(ssh):
    names = {}
    for key in ('ComputerName', 'LocalHostName', 'HostName'):
        status, output = run(ssh, '/usr/sbin/scutil --get ' + key, timeout=20)
        if status:
            if key == 'HostName' and status == 1 and output.strip() == 'HostName: not set':
                names[key] = None
                continue
            raise ValueError(f'Could not read {key}: {output.strip()}')
        names[key] = output.rstrip('\r\n')
    return names


def prompt_hostname():
    print('  Use 1–63 ASCII letters, digits, or hyphens; start/end with a letter or digit.')
    print('  Example: ARISTA-R3-S3-4-Mac-BE-203-120')
    while True:
        hostname = input('  Enter desired hostname for all three names (Enter to keep current): ').strip()
        if not hostname:
            return None
        if re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', hostname):
            return hostname
        print('  Invalid hostname. Use a single name without spaces, dots, or a .local suffix.')


def configure_hostname(ssh, sudo_password):
    print('\n3.9. Configure Hostname', flush=True)
    try:
        current = read_client_names(ssh)
        for key, value in current.items():
            print(f'  Current {key}: {value if value is not None else "Not set"}')
        hostname = prompt_hostname()
        if hostname is None:
            print('  [INFO] Keeping current names; no changes requested.')
            return False
        changed = []
        for key, value in current.items():
            if value == hostname:
                continue
            status, _ = run(
                ssh, "/usr/bin/sudo -S -p '' /usr/sbin/scutil --set "
                + key + ' ' + shlex.quote(hostname), sudo_password + '\n', timeout=20,
            )
            if status:
                raise ValueError(f'macOS did not accept {key}')
            changed.append(key)
        verified = read_client_names(ssh)
        if any(value != hostname for value in verified.values()):
            raise ValueError('One or more names did not match on readback')
        for key in verified:
            label = 'UPDATED' if key in changed else 'OK'
            print(f'  [{label}] {key}: {hostname}')
        print(f'  [INFO] Configured local name: {hostname}.local (network conflicts may add a suffix).')
        return False
    except (OSError, paramiko.SSHException, EOFError, ValueError) as exc:
        print(f'  [PENDING] Hostname configuration incomplete: {exc}')
        print('  Rerun to finish; any names already applied remain in effect.')
        return True


def configure_auto_updates(ssh, sudo_password):
    print('\n3.10. Enable Auto Update', flush=True)
    print('  Checking automatic update preferences; applying changes only if needed...', flush=True)
    try:
        status, _ = run(
            ssh, "/usr/bin/sudo -S -p '' /bin/bash -c " + shlex.quote(AUTO_UPDATE_SCRIPT),
            sudo_password + '\n', timeout=45, stream=True,
        )
    except (OSError, paramiko.SSHException, EOFError) as exc:
        print(f'  [PENDING] Automatic update preferences could not be verified: {exc}')
        return True
    if status:
        print('  [PENDING] Automatic update configuration is incomplete; review the output above.')
    return status != 0


def configure_lldp(ssh, sudo_password, remote_paths):
    print('\n3.11. LLDP Installation', flush=True)
    print(INTERNET_INSTALL_NOTE, flush=True)
    while True:
        try:
            choice = input('  Install and configure LLDP (lldpd)? [y/N]: ').strip().lower()
        except EOFError:
            choice = 'n'
        if choice in ('', 'n', 'no'):
            print('  [SKIPPED] LLDP setup skipped.')
            return False
        if choice in ('y', 'yes'):
            break
        print('  Please enter yes or no.')
    print('  Checking Homebrew, shell environment, lldpd, and its system service...', flush=True)
    try:
        with ssh.open_sftp() as sftp:
            sftp.get_channel().settimeout(30)
            script_path = upload_private_file(ssh, sftp, LLDP_SCRIPT.encode(), remote_paths)
        status, _ = run(
            ssh, '/bin/bash ' + shlex.quote(script_path), sudo_password + '\n',
            timeout=LLDP_SETUP_TIMEOUT, stream=True, private_pty=True,
        )
    except (OSError, paramiko.SSHException, EOFError, RuntimeError) as exc:
        print(f'  [PENDING] LLDP installation could not be completed: {exc}')
        return True
    if status:
        print('  [PENDING] LLDP setup incomplete. Review Homebrew/Command Line Tools errors above, then rerun.')
    return status != 0


def configure_wifiagent(ssh):
    """Upload and extract the package, leaving install.sh ready to run manually."""
    print("\n3.12. WiFiAgent Configuration Steps", flush=True)
    while True:
        try:
            choice = input("  Do you want to SCP and extract the Wi-Fi agent ZIP on the client? [y/N]: ").strip().lower()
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
        with ssh.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            remote_home = sftp.normalize(".")
            archive_path = posixpath.join(remote_home, WIFIAGENT_ARCHIVE.name)
            print(f"  Copying Wi-Fi agent ZIP to: {archive_path}", flush=True)
            sftp.put(str(WIFIAGENT_ARCHIVE), archive_path, confirm=True)
            sftp.chmod(archive_path, 0o600)
        print(f"  [OK] ZIP copied and retained: {archive_path}")
        install_dir = posixpath.join(remote_home, WIFIAGENT_ARCHIVE.stem)
        installer_path = posixpath.join(install_dir, "install.sh")
        print("  Extracting ZIP and making install.sh executable...", flush=True)
        command = (
            "/usr/bin/unzip -oq " + shlex.quote(archive_path)
            + " -d " + shlex.quote(remote_home)
            + " && /bin/chmod +x " + shlex.quote(installer_path)
            + " && /bin/test -x " + shlex.quote(installer_path)
        )
        status, output = run(ssh, command, timeout=120)
        if status:
            raise RuntimeError("Extraction or chmod failed: " + (output.strip() or f"exit status {status}"))
        print(f"  [OK] Extracted package: {install_dir}")
        print("  [OK] install.sh is executable and ready to run manually.")
        print("  Run on the client:")
        print(f"    cd {shlex.quote(install_dir)} && ./install.sh")
        print("  Manifest JSON URL: https://pune-abz-tftp.dt1.wifi.arista.cloud/tftp/misc/wifiagent/manifest.json")
        return False
    except (OSError, paramiko.SSHException, EOFError, ValueError, RuntimeError) as exc:
        print(f"  [PENDING] Wi-Fi agent package preparation failed: {exc}")
        return True


def make_auto_login_script(password):
    """Encode loginwindow's credential file without exposing plaintext in argv."""
    if not password or '\0' in password:
        raise ValueError('Automatic login password must be nonempty and cannot contain NUL')
    key = bytes.fromhex('7d895223d2bcddeaa3b91f')
    meaningful = password.encode('utf-8') + b'\0'
    padded = meaningful.ljust(((len(meaningful) + len(key) - 1) // len(key)) * len(key), b'\0')
    encoded = bytes(byte ^ key[index % len(key)] for index, byte in enumerate(padded))
    return (AUTO_LOGIN_SCRIPT
            .replace('__AUTOLOGIN_PASSWORD_B64__', base64.b64encode(encoded).decode('ascii'))
            .replace('__AUTOLOGIN_PASSWORD_PREFIX_B64__', base64.b64encode(encoded[:len(meaningful)]).decode('ascii'))
            .replace('__AUTOLOGIN_PREFIX_LENGTH__', str(len(meaningful))))


def make_remote_script(vnc_password):
    if not vnc_password.isascii() or not vnc_password or any(
        ord(char) < 32 or ord(char) > 126 for char in vnc_password
    ):
        raise ValueError("VNC_PASSWORD must be nonempty and contain printable ASCII characters")
    if len(vnc_password) > 16:
        raise ValueError("This password-file implementation supports at most 16 ASCII characters; refusing to truncate")
    key = bytes.fromhex("1734516e8ba8c5e2ff1c39567390adca")
    padded = vnc_password.encode("ascii").ljust(16, b"\0")
    encoded = bytes(a ^ b for a, b in zip(padded, key)).hex().upper()
    return REMOTE_SCRIPT.replace("__VNC_PASSWORD_HEX__", encoded)


class ConsoleReport:
    """Present setup results without changing configuration operations."""
    def __init__(self):
        self.color = sys.stdout.isatty() and 'NO_COLOR' not in os.environ
        self.current = 'Startup'
        self.sections = {}
        self.started = time.monotonic()
        self.blank = True
        self.review_context = False
        self.connected = False

    def emit(self, text='', error=False, yellow=False):
        if error and self.color:
            text = '\033[31m' + text + '\033[0m'
        elif yellow and self.color:
            text = '\033[33m' + text + '\033[0m'
        builtins.print(text, flush=True)
        self.blank = not text or text.endswith('\n')

    def space(self):
        if not self.blank:
            self.emit()

    def line(self, line, stderr=False):
        line = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', line.rstrip('\r'))
        text = line.strip()
        if not text:
            self.space()
            return
        if re.match(r'^3\.\d+(?:\.\d+)?\.\s+\S', text) or text.startswith('Cleaning up remote setup files'):
            section = text.startswith('3.')
            self.current = text if section else 'Cleanup'
            self.sections.setdefault(self.current, [])
            self.review_context = False
            self.space()
            if section:
                self.emit('=' * 64)
            self.emit(text)
            if section:
                self.emit('=' * 64)
            self.emit()
            return
        tag = re.search(r'\[(OK|UPDATED|ERROR|PENDING|WARNING|WARN|MANUAL|SKIPPED|INFO|NOTE|ACTION REQUIRED)\]', text)
        status = tag.group(1) if tag else None
        if status == 'WARN':
            status = 'WARNING'
        elif status == 'ACTION REQUIRED' or (status == 'NOTE' and 'manual' in text.lower()):
            status = 'MANUAL'
        if not status:
            if text.startswith(('Setup failed:', 'ERROR:', 'Error:')) or 'execution error:' in text.lower():
                status = 'ERROR'
            elif text.startswith('PENDING:'):
                status = 'PENDING'
            elif stderr:
                status = 'ERROR'
        if status:
            entries = self.sections.setdefault(self.current, [])
            if (status, text) not in entries:
                entries.append((status, text))
            self.review_context = status in {'ERROR', 'PENDING', 'WARNING', 'MANUAL'}
        elif self.review_context:
            entries = self.sections[self.current]
            previous_status, previous_text = entries[-1]
            entries[-1] = (previous_status, previous_text + '\n' + line)
        self.emit(line, error=status == 'ERROR', yellow=text == INTERNET_INSTALL_NOTE.strip())

    def command_result(self, status):
        if status:
            label = 'PENDING' if status == 2 else 'ERROR'
            self.line(f'  [{label}] Remote command returned exit code {status}; review this section.')

    def summary(self, exit_code):
        self.emit('\n\n' + '=' * 64)
        self.emit('SETUP SUMMARY')
        self.emit('=' * 64)
        counts = {status: sum(s == status for entries in self.sections.values() for s, _ in entries)
                  for status in ('OK', 'UPDATED', 'MANUAL', 'SKIPPED', 'ERROR', 'PENDING', 'WARNING')}
        self.emit(f"  OK: {counts['OK']} | UPDATED: {counts['UPDATED']} | MANUAL: {counts['MANUAL']} | SKIPPED: {counts['SKIPPED']}")
        self.emit(f"  ERRORS: {counts['ERROR']} | PENDING / WARNINGS: {counts['PENDING'] + counts['WARNING']}", error=bool(counts['ERROR']))
        self.emit()
        self.emit('  STATUS      SECTION')
        self.emit('  ' + '-' * 62)
        attention = []
        for title, entries in self.sections.items():
            statuses = {status for status, _ in entries}
            label = next((s for s in ('ERROR', 'PENDING', 'WARNING', 'MANUAL', 'UPDATED', 'OK', 'SKIPPED', 'INFO', 'NOTE') if s in statuses), 'REVIEW')
            self.emit(f'  {label:11} {title}', error=label == 'ERROR')
            attention.extend((title, status, message) for status, message in entries
                             if status in {'ERROR', 'PENDING', 'WARNING', 'MANUAL'})
        if attention:
            self.emit('\n' + '*' * 64)
            self.emit('MANUAL ACTIONS / ITEMS TO REVIEW')
            self.emit('*' * 64)
            self.emit()
            review_sections = {}
            for title, status, message in sorted(attention, key=lambda item: {'ERROR': 0, 'PENDING': 1, 'WARNING': 1, 'MANUAL': 2}[item[1]]):
                review_sections.setdefault(title, []).append((status, message))
            for title, items in review_sections.items():
                self.emit(title)
                for status, message in items:
                    for line in message.splitlines():
                        self.emit('  ' + line.strip(), error=status == 'ERROR')
                self.emit()
        if self.connected:
            self.emit('\nReboot the device for changes to take effect; some settings require a reboot. No automatic reboot was performed.', error=True)
        self.emit(f'\nSetup exit code: {exit_code} | Elapsed: {time.monotonic() - self.started:.0f}s')
        self.emit('Counts refer to reported checks. Only reached sections are listed; review pending checks above.')


REPORT = None


def print(*values, sep=' ', end='\n', file=None, flush=False):
    """Format this script's messages while leaving other modules alone."""
    if REPORT is None:
        return builtins.print(*values, sep=sep, end=end, file=file, flush=flush)
    for line in sep.join(str(value) for value in values).splitlines():
        REPORT.line(line, stderr=file is sys.stderr)


class RemoteConsole:
    """Buffer streamed lines for reporting; leave raw SSH output unchanged."""
    def __init__(self):
        self.decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self.buffer = ''

    def feed(self, chunk, final=False):
        self.buffer += self.decoder.decode(chunk, final=final)
        while '\n' in self.buffer:
            line, self.buffer = self.buffer.split('\n', 1)
            REPORT.line(line)
        if final and self.buffer:
            REPORT.line(self.buffer)
            self.buffer = ''


class ConfirmHostKey(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        fingerprint = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
        print(f"First connection to {hostname}: {key.get_name()} SHA256:{fingerprint}")
        if input("Verify this fingerprint with the client. Trust and save it? [y/N]: ").strip().lower() != "y":
            raise paramiko.SSHException("Host key was not accepted")
        client.get_host_keys().add(hostname, key.get_name(), key)
        client.save_host_keys(str(Path.home() / ".ssh" / "known_hosts"))


def run(ssh, command, data=None, timeout=90, stream=False, private_pty=False):
    # Homebrew's installer uses sudo -n internally. A shared terminal lets its
    # children reuse sudo authentication without putting a password in argv/env.
    marker = b'__MAC_SETUP_INPUT_READY__\r\n'
    if private_pty:
        command = "/bin/stty -echo && /usr/bin/printf '__MAC_SETUP_INPUT_READY__\\n' && " + command
    stdin, stdout, _ = ssh.exec_command(command, timeout=timeout, **({'get_pty': True} if private_pty else {}))
    if data is not None and not private_pty:
        stdin.write(data)
        stdin.flush()
    if not private_pty:
        stdin.channel.shutdown_write()
    channel = stdout.channel
    started = time.monotonic()
    deadline = started + timeout
    handshake_deadline = started + min(timeout, 15)
    chunks = []
    ready = not private_pty
    handshake = b''
    consoles = [RemoteConsole(), RemoteConsole()] if stream and REPORT is not None else None

    def collect(chunk, stderr=False):
        chunks.append(chunk)
        if consoles is not None:
            consoles[int(stderr)].feed(chunk)
        elif stream:
            builtins.print(chunk.decode("utf-8", errors="replace"), end="", flush=True)

    try:
        while True:
            while channel.recv_ready():
                chunk = channel.recv(65536)
                if not ready:
                    handshake += chunk
                    if marker in handshake:
                        before, after = handshake.split(marker, 1)
                        collect(before)
                        ready = True
                        if data is not None:
                            stdin.write(data)
                            stdin.flush()
                        collect(after)
                    elif len(handshake) > 65536:
                        channel.close()
                        raise RuntimeError('Could not establish a private terminal for sudo')
                else:
                    collect(chunk)
            while channel.recv_stderr_ready():
                collect(channel.recv_stderr(65536), stderr=True)
            if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                break
            if not ready and time.monotonic() > handshake_deadline:
                channel.close()
                raise RuntimeError('Private terminal handshake timed out; password was not sent')
            if time.monotonic() > deadline:
                channel.close()
                raise TimeoutError("Remote command timed out; some settings may already have been applied")
            time.sleep(0.05)
    finally:
        if consoles is not None:
            for console in consoles:
                console.feed(b'', final=True)
    if not ready:
        raise RuntimeError('Remote terminal could not disable input echo; password was not sent')
    status = channel.recv_exit_status()
    if consoles is not None:
        REPORT.command_result(status)
    return status, b"".join(chunks).decode("utf-8", errors="replace")


def upload_private_file(ssh, sftp, payload, remote_paths):
    status, output = run(ssh, "/usr/bin/mktemp /tmp/mac-client-setup.XXXXXXXX")
    if status:
        raise RuntimeError("Could not create remote temporary file: " + output)
    remote_path = output.strip()
    remote_paths.append(remote_path)
    sftp.putfo(io.BytesIO(payload), remote_path)
    sftp.chmod(remote_path, 0o600)
    return remote_path


def cleanup_remote_files(ssh, remote_paths):
    """Remove only exact files reserved by this invocation; report failures."""
    if not remote_paths:
        return True
    try:
        with ssh.open_sftp() as sftp:
            sftp.get_channel().settimeout(15)
            for remote_path in list(reversed(remote_paths)):
                try:
                    sftp.remove(remote_path)
                except OSError as exc:
                    if exc.errno != errno.ENOENT:
                        print(f"  [PENDING] Could not remove remote temporary file {remote_path}: {exc}", file=sys.stderr)
                        continue
                remote_paths.remove(remote_path)
    except (OSError, paramiko.SSHException, EOFError) as exc:
        print(f"  [PENDING] Remote cleanup could not finish over SSH: {exc}", file=sys.stderr)
    return not remote_paths


def main():
    global REPORT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ip", help="IP address of the macOS client")
    parser.add_argument("--port", type=int, default=SSH_PORT, help="SSH port (default: 22)")
    parser.add_argument("--banner-timeout", type=float, default=SSH_BANNER_TIMEOUT,
                        help="Seconds to wait for the SSH greeting (default: 60)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or args.banner_timeout <= 0:
        parser.error("port must be 1–65535 and banner-timeout must be positive")
    vnc_password = VNC_PASSWORD
    password = SSH_PASSWORD or getpass.getpass("SSH password: ")
    sudo_password = SUDO_PASSWORD if SUDO_PASSWORD is not None else password
    if not sudo_password:
        sudo_password = getpass.getpass("sudo password: ")
    if "\n" in sudo_password or "\r" in sudo_password:
        parser.error("sudo password cannot contain a newline")
    auto_user = AUTO_LOGIN_USERNAME or SSH_USERNAME
    auto_password = AUTO_LOGIN_PASSWORD if AUTO_LOGIN_PASSWORD is not None else password
    if not auto_user or '/' in auto_user or any(ord(c) < 32 for c in auto_user):
        parser.error("Automatic login requires a valid local username")
    try:
        auto_script = make_auto_login_script(auto_password)
        auto_credentials = plistlib.dumps({"Username": auto_user, "Password": auto_password})
    except (ValueError, TypeError) as exc:
        parser.error(str(exc))
    REPORT = ConsoleReport()
    ssh = paramiko.SSHClient()
    known_hosts = Path.home() / ".ssh" / "known_hosts"
    known_hosts.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    ssh.load_system_host_keys()
    if known_hosts.exists():
        ssh.load_host_keys(str(known_hosts))
    ssh.set_missing_host_key_policy(ConfirmHostKey())
    # Paramiko otherwise prints a worker-thread traceback before our handled error.
    ssh_logger = logging.getLogger("mac_client_setup.ssh")
    ssh_logger.addHandler(logging.NullHandler())
    ssh_logger.propagate = False
    ssh.set_log_channel(ssh_logger.name)
    remote_paths = []
    connected = False
    pending = False
    try:
        print("\n3.1. SSH Setup", flush=True)
        print("  [INFO] SSH (Remote Login) must already be enabled on the client to perform setup.")
        print(f"  Connecting to {args.ip}:{args.port}...", flush=True)
        ssh.connect(args.ip, port=args.port, username=SSH_USERNAME, password=password,
                    timeout=SSH_CONNECT_TIMEOUT, banner_timeout=args.banner_timeout,
                    auth_timeout=SSH_AUTH_TIMEOUT, allow_agent=False, look_for_keys=False)
        connected = True
        REPORT.connected = True
        print("  [OK] SSH is enabled and login succeeded; continuing to section 3.2.", flush=True)
        status, output = run(ssh, "uname -s; sw_vers -productVersion")
        if status or not output.startswith("Darwin\n"):
            raise RuntimeError("Target is not a supported macOS client: " + output.strip())
        print(f"  Connected: macOS {output.splitlines()[-1]}", flush=True)
        print("  Checking administrator access...", flush=True)
        status, output = run(ssh, "/usr/bin/sudo -S -k -p '' -v", sudo_password + "\n", timeout=30)
        if status:
            raise RuntimeError("sudo authentication failed: " + output.strip())
        print("\n3.2. VNC Setup (Screen Sharing)", flush=True)
        while True:
            try:
                choice = input("  Do you want to configure VNC (Screen Sharing)? [y/N]: ").strip().lower()
            except EOFError:
                choice = "n"
            if choice in ("", "n", "no", "y", "yes"):
                break
            print("  Please enter yes or no.")
        if choice in ("y", "yes"):
            try:
                remote_script = make_remote_script(vnc_password)
            except ValueError as exc:
                raise RuntimeError(str(exc)) from exc
            print("  Checking existing Screen Sharing settings; applying changes only if needed...", flush=True)
            with ssh.open_sftp() as sftp:
                sftp.get_channel().settimeout(30)
                remote_path = upload_private_file(ssh, sftp, remote_script.encode(), remote_paths)
            # Password travels over encrypted SSH stdin, never a command argument.
            status, output = run(ssh, "/usr/bin/sudo -S -p '' /bin/bash " + shlex.quote(remote_path),
                                 sudo_password + "\n", stream=True)
            if status:
                raise RuntimeError("Screen Sharing configuration failed; review the output above. Settings may be partially applied.")
            print("  Checking VNC connectivity...", flush=True)
            try:
                with socket.create_connection((args.ip, 5900), timeout=5) as connection:
                    connection.settimeout(5)
                    banner = b""
                    while len(banner) < 12:
                        part = connection.recv(12 - len(banner))
                        if not part:
                            break
                        banner += part
                    if not banner.startswith(b"RFB "):
                        raise OSError("port 5900 did not return a VNC protocol greeting")
                print("  [OK] VNC reachable: TCP 5900")
            except OSError as exc:
                print(f"PENDING: VNC is not reachable from this controller: {exc}")
                print("Check Screen Sharing approval, firewall, and network access on the client.")
                print("On the target: System Settings > General > Sharing > Screen Sharing; turn OFF then ON.")
                pending = True
            print(f"\n  Connect: vnc://{args.ip}")
            print(f"  Configured VNC password: {vnc_password} (no username)")
            print(f"  macOS registered user: {SSH_USERNAME}")
            print(f"  macOS account password: {password}")
            print("  [PENDING] Verify desktop visibility and mouse/keyboard control in Screen Sharing.")
            print("  If the viewer says 'Screen Sharing is not permitted':")
            print("    On the TARGET Mac: System Settings > General > Sharing > Screen Sharing.")
            print("    Turn Screen Sharing OFF, then ON; authenticate if requested.")
            print("    Confirm All users and the VNC password option, then reconnect.")
            print("  A listening VNC port does not establish macOS screen access permission.")
            print("  Any required Screen Sharing OFF/ON toggle is left to the user in System Settings.")
        else:
            print("  [SKIPPED] VNC setup skipped; continuing to section 3.3.")
        print("\n3.3. Enable Automatic Login", flush=True)
        print(f"  Account: {auto_user}", flush=True)
        print("  Checking FileVault and existing automatic-login settings...", flush=True)
        with ssh.open_sftp() as sftp:
            sftp.get_channel().settimeout(30)
            auto_path = upload_private_file(ssh, sftp, auto_script.encode(), remote_paths)
            credentials_path = upload_private_file(ssh, sftp, auto_credentials, remote_paths)
        status, output = run(
            ssh,
            "/usr/bin/sudo -S -p '' /bin/bash " + shlex.quote(auto_path) + " " + shlex.quote(credentials_path),
            sudo_password + "\n", timeout=120, stream=True,
        )
        if status == 2:
            pending = True
        elif status:
            raise RuntimeError("Automatic login setup failed; review section 3.3 above. Some settings may be applied.")
        icmp_pending = configure_icmp(ssh, sudo_password, args.ip)
        show_location_instructions(ssh, sudo_password)
        power_pending = configure_power_settings(ssh, sudo_password, password)
        # Apply network preference before Homebrew/iTerm2 downloads. Ethernet
        # may provide lab/SSH access while only Wi-Fi has internet access.
        wifi_pending = configure_wifi_priority(ssh, sudo_password)
        ui_pending = configure_ui_cleanup(ssh, sudo_password, remote_paths)
        hostname_pending = configure_hostname(ssh, sudo_password)
        updates_pending = configure_auto_updates(ssh, sudo_password)
        lldp_pending = configure_lldp(ssh, sudo_password, remote_paths)
        wifiagent_pending = configure_wifiagent(ssh)
        pending = (pending or icmp_pending or power_pending or ui_pending
                   or wifi_pending or hostname_pending or updates_pending or lldp_pending
                   or wifiagent_pending)
        return 2 if pending else 0
    except (paramiko.SSHException, OSError, RuntimeError, EOFError) as exc:
        print(f"Setup failed: {exc}", file=sys.stderr)
        if not connected:
            print("No client settings were changed. SSH connection/authentication did not complete.",
                  file=sys.stderr)
            print("If SSH is disabled, enable Remote Login on the TARGET Mac in "
                  "System Settings > General > Sharing, then rerun. "
                  "This SSH script cannot enable SSH while SSH is unavailable.", file=sys.stderr)
        if "Error reading SSH protocol banner" in str(exc):
            print(
                f"The SSH greeting was not received successfully within {args.banner_timeout:g}s. "
                "This occurs before password authentication.\n"
                "Check the same IP/port with the native SSH client:\n"
                f"  ssh -vv -o ConnectTimeout=60 -p {args.port} "
                f"{shlex.quote(SSH_USERNAME + '@' + args.ip)}\n"
                "If native SSH also stalls, check the IP, Remote Login, VPN/network path, "
                "and whether this port actually serves SSH.\n"
                "If native SSH succeeds, share its diagnostic output with passwords omitted.",
                file=sys.stderr,
            )
        return 1
    finally:
        if remote_paths:
            print("\nCleaning up remote setup files...", flush=True)
            if cleanup_remote_files(ssh, remote_paths):
                print("  [OK] Temporary setup helpers and uploads: Removed")
        ssh.close()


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
