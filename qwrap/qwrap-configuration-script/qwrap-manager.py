#!/usr/bin/env python3
'''
* Standalone, non-interactive QWRAP AP configure/deconfigure tool.

* Drives the QWRAP AP CLI directly over SSH (via pexpect), with no SWAT library dependency. AP list/params come from the file named in config_file_path below.

* All APs are processed concurrently (ThreadPoolExecutor). Within a single AP, its own radios are configured sequentially (few CLI commands per AP).
'''

import argparse
import glob
import importlib.util
import json
import logging
import os
import re
import socket
import sys
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed

import pexpect
import requests
from OpenSSL import crypto

# Silence noisy/irrelevant warnings and library-internal DEBUG/INFO logging
# (e.g. urllib3's LibreSSL notice, requests/urllib3 per-request connection
# logs) so --debug output stays focused on this tool's own messages.
warnings.filterwarnings('ignore', message='.*OpenSSL.*')
for _noisyLogger in ('urllib3', 'requests'):
    logging.getLogger(_noisyLogger).setLevel(logging.WARNING)

# Path to the qwrap config file (AP_LIST, DEFAULT_CLI_USERNAME/PASSWORD) to
# use for this run, 
# EG: config_file_path = "/Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-config-file-template.py"
config_file_path = "/Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-4xx-testing/s1-4xx.py"

AP_LIST              = None
DEFAULT_CLI_USERNAME = None
DEFAULT_CLI_PASSWORD = None


def loadConfig():
    '''Load AP_LIST/DEFAULT_CLI_USERNAME/DEFAULT_CLI_PASSWORD from
    config_file_path and store them as this module's globals for the rest of
    the script to use.'''
    global AP_LIST, DEFAULT_CLI_USERNAME, DEFAULT_CLI_PASSWORD

    path = os.path.abspath(config_file_path)
    if not os.path.isfile(path):
        log.error(f'config_file_path {path!r} does not exist')
        sys.exit(1)
    spec   = importlib.util.spec_from_file_location('qwrap_config_user', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    log.info(f'Loaded AP config from {path}')

    AP_LIST              = module.AP_LIST
    DEFAULT_CLI_USERNAME = module.DEFAULT_CLI_USERNAME
    DEFAULT_CLI_PASSWORD = module.DEFAULT_CLI_PASSWORD

# Wifi OTP signing endpoint used by the arista-ssh-agent Response[...] challenge/
# response prompt (same as SWAT's otpLib.getWifiOTP()).
WIFI_OTP_URL = 'https://license.aristanetworks.com/sign/wifi-otp/'
WIFI_OTP_KEY = 'd9ca932a4bc8fbaaa5021b00e14dd453d469eaaf'


def getWifiOtp(challenge):
    header = {
        'Authorization': f'Token {WIFI_OTP_KEY}',
        'Content-Type':  'application/json',
    }
    payload = json.dumps({'message': challenge})
    response = requests.post(WIFI_OTP_URL, headers=header, data=payload, allow_redirects=True)
    if response.status_code != 201:
        raise RuntimeError(f'Wifi OTP request failed ({response.status_code}) for challenge {challenge}')
    return response.json()['signature']

logging.basicConfig(level=logging.INFO, format='%(asctime)s  %(levelname)-9s%(message)s', datefmt='%H:%M:%S')
log = logging.getLogger('qwrap_manager')

ROOT_PROMPT   = r'#\s*$'
CONFIG_PROMPT = r'\[config\]\$ '
PORTAL_AUTH_DELAY = 20
MISC_KEY_MAP  = {
    'keyMgmt':        'key-mgmt',
    'bssid':          'bssid',
    'groupCipher':    'group',
    'pairwiseCipher': 'pairwise',
    'ieee80211w':     'ieee80211w',
    'protocol':       'protocol',
    'channelWidth':   'channel-width',
}


def _sshEnv():
    '''Env needed so pexpect can see the Arista SSH Forwarding Agent (for the
    'arista-ssh-agent' Response[...] challenge/response prompt), same as SWAT's
    cliLib._createSshSession().'''
    env = {'TERM': 'dumb', 'HOME': os.environ.get('HOME')}
    sshAgentSocket = os.environ.get('SSH_AUTH_SOCK')
    if sshAgentSocket:
        env['SSH_AUTH_SOCK'] = sshAgentSocket
    return env


def _authenticate(child, password, host, promptPattern=None, timeout=30):
    '''Shared login challenge/response loop (RSA/password/OTP), same as SWAT's
    cliLib._createSshSession(). Used for both interactive SSH sessions (where
    promptPattern is the shell prompt to land on) and one-shot scp transfers
    (where promptPattern is None and we just wait for EOF once authenticated).'''
    patterns = ['continue connecting', '[Pp]assword:', r'Response\[([^\]]{54})', 'Enter .*code',
                pexpect.EOF, pexpect.TIMEOUT]
    if promptPattern:
        patterns = [promptPattern] + patterns
        offset   = 1
    else:
        offset = 0

    while True:
        result = child.expect(patterns, timeout=timeout)
        if promptPattern and result == 0:
            return
        idx = result - offset
        if idx == 0:
            child.sendline('yes')
        elif idx == 1:
            child.sendline(password)
        elif idx == 2:
            # arista-ssh-agent challenge/response prompt. Sign the challenge
            # via the Wifi OTP endpoint and send the resulting one-time
            # password back, same as SWAT's cueBase.createCliSession().
            challenge = child.match.group(1)
            child.sendline(getWifiOtp(challenge))
        elif idx == 3:
            raise RuntimeError(f'{host}: MFA/OTP prompt received but not supported by this script')
        elif idx == 4:
            # EOF: fine for scp (transfer completed after auth), an error if we
            # were still waiting to land on an interactive shell prompt.
            if promptPattern:
                raise RuntimeError(f'Failed to connect/login to {host}')
            return
        else:
            raise RuntimeError(f'Failed to connect/login to {host}')


def scpToAp(host, username, password, localPath, remoteDst, timeout=60):
    '''SCP a local file to the AP, handling the same login challenge/response as
    QwrapSession. Mirrors CueQwrapCluster.configureQwrapRadios()'s cert upload.'''
    localPath = os.path.expanduser(localPath)
    cmd = (f'scp -O -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
           f'"{localPath}" {username}@{host}:"{remoteDst}"')
    log.info(f'[{host}] [SCP] {localPath} -> {remoteDst}')
    child = pexpect.spawn(cmd, env=_sshEnv(), timeout=timeout, encoding='utf-8')
    try:
        _authenticate(child, password, host, promptPattern=None, timeout=timeout)
        transcript = child.before or ''
        child.close()
        log.debug(f'[{host}] scp transcript: {transcript.strip()!r} (exit={child.exitstatus})')
        if child.exitstatus not in (0, None):
            raise RuntimeError(f'{host}: scp {localPath} -> {remoteDst} failed '
                                f'(exit={child.exitstatus}): {transcript.strip()!r}')
    finally:
        if child.isalive():
            child.close(force=True)


def scpFromAp(host, username, password, remoteSrc, localPath, timeout=60):
    '''SCP a remote file from the AP to the local machine, handling the same
    login challenge/response as QwrapSession. Mirrors scpToAp() but reversed.'''
    localPath = os.path.expanduser(localPath)
    cmd = (f'scp -O -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
           f'{username}@{host}:"{remoteSrc}" "{localPath}"')
    log.info(f'[{host}] [SCP] {remoteSrc} -> {localPath}')
    child = pexpect.spawn(cmd, env=_sshEnv(), timeout=timeout, encoding='utf-8')
    try:
        _authenticate(child, password, host, promptPattern=None, timeout=timeout)
        transcript = child.before or ''
        child.close()
        log.debug(f'[{host}] scp transcript: {transcript.strip()!r} (exit={child.exitstatus})')
        if child.exitstatus not in (0, None):
            raise RuntimeError(f'{host}: scp {remoteSrc} -> {localPath} failed '
                                f'(exit={child.exitstatus}): {transcript.strip()!r}')
    finally:
        if child.isalive():
            child.close(force=True)


class QwrapSession:
    '''Minimal SSH CLI session to a QWRAP AP (root -> config shell), no SWAT dependency.'''

    def __init__(self, host, username, password, timeout=30):
        self.host    = host
        self.timeout = timeout

        cmd = f'ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null {username}@{host}'
        self.child = pexpect.spawn(cmd, env=_sshEnv(), timeout=timeout, encoding='utf-8')
        try:
            _authenticate(self.child, password, host, promptPattern=ROOT_PROMPT, timeout=timeout)
        except Exception:
            self.child.close(force=True)
            raise
        self._inConfig = False

    def _toConfig(self):
        if not self._inConfig:
            self.child.sendline('su - config')
            self.child.expect(CONFIG_PROMPT)
            self._inConfig = True

    def configSend(self, cmd, timeout=120):
        self._toConfig()
        log.info(f'[{self.host}] [CLI] {redactPortalSecrets(cmd)}')
        self.child.sendline(cmd)
        self.child.expect(CONFIG_PROMPT, timeout=timeout)
        output = self.child.before
        log.debug(f'[{self.host}] CLI raw output: {redactPortalSecrets(output)!r}')
        return output

    def rootSend(self, cmd, timeout=60):
        if self._inConfig:
            self.child.sendline('exit')
            self.child.expect(ROOT_PROMPT)
            self._inConfig = False
        log.info(f'[{self.host}] [ROOT] {cmd}')
        self.child.sendline(cmd)
        self.child.expect(ROOT_PROMPT, timeout=timeout)
        output = self.child.before
        log.debug(f'[{self.host}] CLI raw output: {output!r}')
        return output

    def rebootAp(self, timeout=10):
        '''Send "reboot" at the root shell (mirrors CueApCommon.reboot()'s
        self._rootSend('reboot', reboot=True)) and don't wait for a prompt
        afterward, since the AP disconnects the SSH session almost
        immediately. Fire-and-forget: does not wait for the AP to come back.'''
        if self._inConfig:
            self.child.sendline('exit')
            try:
                self.child.expect(ROOT_PROMPT, timeout=self.timeout)
            except (pexpect.EOF, pexpect.TIMEOUT):
                pass
            self._inConfig = False
        self.child.sendline('reboot')
        try:
            self.child.expect(ROOT_PROMPT, timeout=timeout)
        except (pexpect.EOF, pexpect.TIMEOUT):
            pass

    def close(self):
        '''Exit config and SSH cleanly before closing the local terminal.'''
        if not self.child.isalive():
            self.child.close(force=False)
            return
        if self._inConfig:
            self.child.sendline('exit')
            result = self.child.expect([ROOT_PROMPT, pexpect.EOF, pexpect.TIMEOUT], timeout=self.timeout)
            if result == 1:
                self._inConfig = False
                self.child.close(force=False)
                return
            if result == 2:
                log.warning(f'{self.host}: config exit timed out; forcing SSH cleanup')
                self.child.close(force=True)
                return
            self._inConfig = False
        self.child.sendline('exit')
        result = self.child.expect([pexpect.EOF, pexpect.TIMEOUT], timeout=self.timeout)
        if result == 1:
            log.warning(f'{self.host}: SSH exit timed out; forcing SSH cleanup')
        self.child.close(force=result == 1)


def redactPortalSecrets(text):
    return re.sub(r'(portal-(?:secret-key|password)\s+)"(?:\\.|[^"\\])*"',
                  r'\1"<redacted>"', text)


def parsePortalClientIds(value):
    '''Return explicit client IDs or None to discover them on the AP.'''
    if value in (None, ''):
        return None
    if not isinstance(value, str) or not re.fullmatch(r'\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*', value):
        raise ValueError('clientIds must be comma-separated IDs/ranges, e.g. "1,4-8,28"')
    ids = set()
    for part in value.split(','):
        limits = [int(number) for number in part.split('-')]
        start, end = limits[0], limits[-1]
        if not 1 <= start <= end <= 28:
            raise ValueError('Portal client IDs/ranges must be within 1-28 and ascending')
        ids.update(range(start, end + 1))
    return sorted(ids)


def portalClientIdsArgument(value):
    parsePortalClientIds(value)
    return value


def portalRadioItems(apInfo, action=None, clientIds=None, version=None, runActions=True):
    '''Resolve CLI > portal dictionary > discovery/client IP settings before SSH.'''
    items = []
    for radio, params in apInfo.get('radios', {}).items():
        if not params:
            continue
        if 'portalType' in params:
            raise ValueError('Move top-level portalType into a nested "portal" dictionary')
        portal = params.get('portal')
        if portal in (None, {}):
            continue
        if not isinstance(portal, dict):
            raise ValueError(f'radio {radio}: portal must be a dictionary')
        if type(radio) is not int or radio not in (0, 1, 2):
            raise ValueError(f'Invalid portal radio ID {radio!r}')
        if getMloEnabled(apInfo):
            raise ValueError('qwrap portal is not supported with mloEnabled: 1')
        portal = dict(portal)
        if portal.get('portalType') not in ('internal', 'external'):
            raise ValueError(f'radio {radio}: portal.portalType must be internal or external')
        for key in ('portalSecretKey', 'portalUsername', 'portalPassword'):
            value = portal.get(key, '')
            if not isinstance(value, str) or any(char in value for char in '\r\n'):
                raise ValueError(f'radio {radio}: {key} must be a single-line string')
            if portal['portalType'] == 'internal' and value:
                raise ValueError(f'radio {radio}: {key} is only supported for external portals')
        if runActions:
            portal['action'] = action if action is not None else portal.get('action', 'auth')
            if portal['action'] not in ('auth', 'logoff'):
                raise ValueError(f'radio {radio}: portal.action must be auth or logoff')
            portal['ids'] = parsePortalClientIds(clientIds if clientIds is not None else portal.get('clientIds'))
            selectedVersion = version if version is not None else portal.get('version')
            if selectedVersion in (None, ''):
                clients = params.get('clients') or {}
                portal['versions'] = [number for key, number in (('ipv4', 4), ('ipv6', 6)) if clients.get(key)]
                if not portal['versions']:
                    raise ValueError(f'radio {radio}: set portal.version or enable clients.ipv4/ipv6')
            elif type(selectedVersion) is not int or selectedVersion not in (4, 6):
                raise ValueError(f'radio {radio}: portal.version must be 4, 6 or ""')
            else:
                portal['versions'] = [selectedVersion]
        items.append((radio, portal))
    return items


def checkPortalRadios(session, items):
    modes = getQwrapRadioModes(session)
    if any(modes.values()):
        raise ValueError('qwrap portal is not supported on an AP with active MLO radios')
    missing = [radio for radio, _ in items if radio not in modes]
    if missing:
        raise ValueError(f'Portal radios are not configured on the AP: {missing}')


def portalRetryCommands(cmd, response):
    '''Build AP CLI retry commands from explicit missing-IP client results.'''
    if ' action auth ' not in cmd:
        return []
    skipped = {}
    for version, clientId, radio in re.findall(
            r'No valid IP version ([46]) address assigned to client (\d+) on radio ([012]), skipping',
            response, re.I):
        skipped.setdefault((radio, version), set()).add(int(clientId))
    groups = {}
    for (radio, version), ids in skipped.items():
        groups.setdefault((collapseRange(ids), version), []).append(radio)
    return [f'qwrap portal radios {",".join(radios)} id {ids} action auth version {version}'
            for (ids, version), radios in groups.items()]


def sendPortalCmd(session, cmd):
    output = session.configSend(cmd, timeout=300)
    output = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', output)
    response = '\n'.join(line.strip() for line in output.splitlines() if line.strip() != cmd).strip()
    for line in response.splitlines():
        if line:
            log.info(f'Portal response: {redactPortalSecrets(line)}')
    if re.search(r'^\s*(?:error\b|fail(?:ed|ure)?\b|invalid\b|.*\b(?:failed|failure|denied)\b)', response, re.I | re.M):
        raise RuntimeError(f'Portal command failed: {redactPortalSecrets(response)}')
    if not response:
        raise RuntimeError('Portal command returned no response; execution could not be confirmed')
    if ' action auth ' in cmd and not re.search(r'Portal authentication\s*completed!', response, re.I):
        raise RuntimeError('Portal authentication completion was not confirmed by the AP')
    if re.search(r'\bskipping\b', response, re.I):
        log.warning('Portal action completed with skipped clients; retry those clients after they acquire an IP address')
        for retryCmd in portalRetryCommands(cmd, response):
            log.warning(f'Copy/paste on the AP CLI to retry skipped clients: {retryCmd}')


def configurePortalSettings(session, items):
    groups = {}
    for radio, portal in items:
        options = f' portal-type {portal["portalType"]}'
        for key, flag in (('portalSecretKey', 'portal-secret-key'),
                          ('portalUsername', 'portal-username'), ('portalPassword', 'portal-password')):
            if portal.get(key):
                value = portal[key].replace('\\', '\\\\').replace('"', '\\"')
                options += f' {flag} "{value}"'
        groups.setdefault(options, []).append(str(radio))
    for options, radios in groups.items():
        sendPortalCmd(session, f'qwrap portal radios {",".join(radios)}{options}')


def runPortalClientActions(session, items):
    if not items:
        return
    output = session.configSend('show qwrap', timeout=300)
    if not re.search(r'Qwrap Mode:', output, re.I) or re.search(r'^\s*error\b', output, re.I | re.M):
        raise RuntimeError('Could not discover portal client IDs from show qwrap')
    groups = {}
    for radio, portal in items:
        actualIds = getCurrentClientIds(session, radio, output=output)
        ids = portal['ids'] if portal['ids'] is not None else actualIds
        if set(ids) - set(actualIds):
            raise ValueError(f'radio {radio}: requested portal client IDs are not present on the AP')
        if not ids:
            log.info(f'radio {radio}: no current clients; skipping portal {portal["action"]}')
            continue
        for version in portal['versions']:
            key = (collapseRange(ids), portal['action'], version)
            groups.setdefault(key, []).append(str(radio))
    # Validate the complete plan before executing any client action.
    for (ids, action, version), radios in groups.items():
        sendPortalCmd(session, f'qwrap portal radios {",".join(radios)} id {ids} action {action} version {version}')


def portalAp(apInfo, action, clientIds=None, version=None, persistOption=None):
    settingsOnly = action == 'configure'
    items = portalRadioItems(apInfo, action=None if settingsOnly else action,
                             clientIds=clientIds, version=version, runActions=not settingsOnly)
    if not items:
        log.info(f'{apInfo["host"]}: no portal dictionaries; skipping portal {action}')
        return
    username, password = _apCredentials(apInfo)
    session = QwrapSession(apInfo['host'], username, password)
    try:
        checkPortalRadios(session, items)
        _applyPersist(session, apInfo['host'], persistOption)
        if settingsOnly:
            configurePortalSettings(session, items)
        else:
            runPortalClientActions(session, items)
    finally:
        session.close()


def validateRadioPhy(radioId, params):
    '''Check band/PHY/width combinations using Qwraptor compatibility rules.'''
    protocol = params.get('protocol')
    width = params.get('channelWidth')
    allowedProtocols = {0: ('N', 'HE', 'EHT'), 1: ('N', 'VHT', 'HE', 'EHT'), 2: ('HE', 'EHT')}
    allowedWidths = {0: (20, 40), 1: (20, 40, 80, 160), 2: (20, 40, 80, 160, 320)}
    protocolWidths = {'N': (20, 40), 'VHT': (20, 40, 80, 160),
                      'HE': (20, 40, 80, 160), 'EHT': (20, 40, 80, 160, 320)}
    if radioId not in allowedProtocols:
        raise ValueError(f'Invalid radio ID {radioId!r}; expected 0, 1 or 2')
    if (protocol is None) != (width is None):
        raise ValueError(f'radio {radioId}: protocol and channelWidth must both be set or both left as None')
    if protocol is None:
        return
    if protocol not in allowedProtocols[radioId]:
        raise ValueError(f'radio {radioId}: unsupported protocol {protocol!r}')
    if width not in allowedWidths[radioId] or width not in protocolWidths[protocol]:
        raise ValueError(f'radio {radioId}: channelWidth {width!r} is unsupported with protocol {protocol}')


def buildConfigureCmd(radioId, params, mloEnabled=0):
    '''Build a configure command for one radio or a comma-delimited linked set.'''
    ssid     = params['ssid']
    security = params['security']
    for radio in str(radioId).split(','):
        validateRadioPhy(int(radio), params)
    if security not in ('open', 'owe', 'wpa2', 'wpa2-dot1x', 'wpa3', 'wpa3-dot1x', 'wpa3-dot1x-192'):
        raise ValueError(f'Unsupported security {security!r}')
    if mloEnabled and security not in ('wpa3', 'wpa3-dot1x', 'owe'):
        raise ValueError('MLO supports only wpa3, wpa3-dot1x and owe security')
    if params.get('privateKeyPassword') and params.get('eapType') != 'tls':
        raise ValueError('privateKeyPassword is only supported with eapType "tls"')

    cmd = f'qwrap configure radios {radioId} security {security} ssid "{ssid}"'
    if params.get('passphrase'):
        cmd += f' passphrase "{params["passphrase"]}"'
    if params.get('eapType'):
        eapType = params['eapType']
        cmd += f' eap-type {eapType}'
        if eapType == 'peap':
            cmd += f' username "{params["username"]}" password "{params["password"]}"'
        elif eapType == 'tls':
            cmd += (f' username "{params["username"]}" ca-cert "{params["serverCaCertPath"]}"'
                    f' client-cert "{params["digitalCertPath"]}" private-key "{params["privateKeyPath"]}"')
            if params.get('privateKeyPassword'):
                cmd += f' private-key-password "{params["privateKeyPassword"]}"'

    for key, cliKey in MISC_KEY_MAP.items():
        value = params.get(key)
        if value is not None:
            if key == 'ieee80211w':
                modes = ('disabled', 'optional', 'required')
                if value not in modes:
                    raise ValueError(f'ieee80211w must be one of {modes}, got {value!r}')
                value = modes.index(value)
            cmd += f' {cliKey} "{value}"'
    if mloEnabled:
        cmd += ' mlo 1'
    return cmd


def buildAddClientsCmd(radioId, clientParams, mloEnabled=0):
    '''Build a per-radio or shared MLO client-add command.'''
    count = clientParams.get('count')
    if not count:
        return None
    if not 1 <= count <= 28:
        raise ValueError(f'radio {radioId}: clients.count must be 1-28 (got {count})')
    cmd = f'qwrap client add num {count}' if mloEnabled else f'qwrap client add radios {radioId} num {count}'
    if clientParams.get('ipv4'):
        cmd += ' dhcp 1'
    if clientParams.get('ipv6'):
        cmd += ' ipv6 1'
    if clientParams.get('hostnamePrefix'):
        cmd += f' hostname-prefix {clientParams["hostnamePrefix"]}'
    if mloEnabled:
        cmd += ' mlo 1'
    return cmd


def getMloEnabled(apInfo):
    '''Read the AP-wide integer MLO switch (0 or 1).'''
    mloEnabled = apInfo.get('mloEnabled', 0)
    if type(mloEnabled) is not int or mloEnabled not in (0, 1):
        raise ValueError('mloEnabled must be 0 or 1')
    return mloEnabled


def validateMloIpv6(session, radioItems, mloEnabled):
    '''Require build 23.2.0F-12 or later only when adding MLO IPv6 clients.'''
    if not mloEnabled or not any((params.get('clients') or {}).get('count') and
                                (params.get('clients') or {}).get('ipv6') for _, params in radioItems):
        return
    output = session.configSend('show device info', timeout=30)
    buildMatch = re.search(r'^\s*Device build(?: ID)?\s*:\s*(\S+)\s*$', output, re.I | re.M)
    if not buildMatch:
        raise RuntimeError('Could not read Device build from show device info; cannot verify MLO IPv6 support')
    build = buildMatch[1]
    versionMatch = re.fullmatch(r'(\d+)\.(\d+)\.(\d+)[A-Za-z]*-(\d+)', build)
    if not versionMatch:
        raise RuntimeError(f'Unrecognized device build {build!r}; cannot verify MLO IPv6 support')
    if tuple(int(part) for part in versionMatch.groups()) < (23, 2, 0, 12):
        raise ValueError(f'MLO IPv6 requires build 23.2.0F-12 or later (AP build: {build})')


def configuredRadioItems(apInfo):
    '''Copy radio parameters and group identical MLO settings into one command.'''
    items = [(radio, dict(params)) for radio, params in apInfo.get('radios', {}).items() if params]
    mloEnabled = getMloEnabled(apInfo)
    if mloEnabled:
        if len(items) not in (2, 3):
            raise ValueError(
                f'{apInfo["host"]}: MLO requires 2 or 3 nonempty radio dictionaries '
                f'(got {len(items)}); fill two or three radios with identical settings')
        firstParams = items[0][1]
        if any(params != firstParams for _, params in items):
            raise ValueError('MLO radios must have identical configuration and clients dictionaries')
        for radio, params in items:
            validateRadioPhy(radio, params)
        return [(','.join(str(radio) for radio, _ in items), firstParams)]
    return items


def getQwrapRadioModes(session):
    '''Read configured radio IDs and MLO state; older output defaults to non-MLO.'''
    output = session.configSend('show qwrap', timeout=300)
    if 'error' in output.lower() or not re.search(r'Qwrap Mode:', output, re.I):
        raise RuntimeError(f'Could not read QWRAP radio modes: {output}')
    modes = {}
    for block in re.split(r'(?=RADIO-ID:\s*\d+)', output):
        match = re.match(r'RADIO-ID:\s*(\d+)', block)
        if not match:
            continue
        mloMatch = re.search(r'^\s*MLO:\s*(\S+)', block, re.M)
        if mloMatch and mloMatch[1].lower() not in ('yes', 'no'):
            raise RuntimeError(f'Unrecognized MLO state: {mloMatch[0]}')
        modes[int(match[1])] = bool(mloMatch and mloMatch[1].lower() == 'yes')
    return modes


def prepareQwrapMode(session, mloEnabled):
    '''Check MLO capability and deconfigure radios incompatible with the requested mode.'''
    if mloEnabled:
        capabilities = session.rootSend('cat /opt/ap/ap_capability.conf')
        mloSupported = any(
            re.sub(r'[^a-z0-9]', '', key.lower()) == 'wifimlocapability' and value.strip() == '1'
            for line in capabilities.splitlines() if '=' in line
            for key, value in [line.split('=', 1)])
        if not mloSupported:
            raise RuntimeError('MLO requires an AP reporting Wi-Fi MLO capability')
    modes = getQwrapRadioModes(session)
    for currentMode in (False, True):
        radios = [str(radio) for radio, mode in modes.items() if mode == currentMode and mode != mloEnabled]
        if radios:
            cmd = f'no qwrap configure radio {",".join(radios)}'
            if currentMode:
                cmd = 'no qwrap configure mlo 1'
            output = session.configSend(cmd, timeout=300)
            if 'error' in output.lower():
                raise RuntimeError(f'Failed to change QWRAP mode: {output}')


def clientOperationRadios(session, radios, mloEnabled):
    '''Validate actual MLO state and operate on shared clients once.'''
    modes = getQwrapRadioModes(session)
    linked = [radio for radio, mode in modes.items() if mode]
    if bool(linked) != mloEnabled:
        raise ValueError('Configured AP MLO mode differs from mloEnabled; configure radios first')
    if linked:
        if any(radio not in linked for radio in radios):
            raise ValueError('Requested radios are not linked MLO radios')
        return radios[:1]
    return radios


def collapseRange(ids):
    '''Collapse a list of client-id ints into a compact CLI range string, e.g.
    [1,2,3,5] -> "1-3,5", mirroring utilLib.collapseRange().'''
    ids = sorted(ids)
    ranges = []
    start = prev = ids[0]
    for n in ids[1:]:
        if n == prev + 1:
            prev = n
            continue
        ranges.append(f'{start}-{prev}' if start != prev else str(start))
        start = prev = n
    ranges.append(f'{start}-{prev}' if start != prev else str(start))
    return ','.join(ranges)


def getCurrentClientIds(session, radioId, output=None):
    '''Query the AP's current virtual client IDs for one radio by parsing
    "show qwrap" output, mirroring CueApQwrap._getCurrentClientIds()/getQwrapInfo().'''
    if output is None:
        output = session.configSend('show qwrap', timeout=300)
    radioBlocks = re.split(r'(?=RADIO-ID:\s*\d+)', output)
    for block in radioBlocks:
        match = re.match(r'RADIO-ID:\s*(\d+)', block)
        if not match or int(match.group(1)) != radioId:
            continue
        clientIds = []
        for line in block.splitlines():
            idMatch = re.match(r'^\s*(\d+)\s+[0-9a-fA-F:]{17}\s', line)
            if idMatch:
                clientIds.append(int(idMatch.group(1)))
        return clientIds
    return []


def getDeviceInfo(session):
    '''Query "Device model" and "Device MAC address" via "show device info",
    e.g. for naming per-AP artifact files.'''
    output = session.configSend('show device info', timeout=30)
    modelMatch = re.search(r'Device model:\s*(\S+)', output)
    macMatch   = re.search(r'Device MAC address:\s*([0-9A-Fa-f:]+)', output)
    if not modelMatch or not macMatch:
        raise RuntimeError(f'Could not parse device model/MAC from "show device info" output: {output!r}')
    model = modelMatch.group(1)
    mac   = macMatch.group(1).replace(':', '').upper()
    return model, mac


QWRAP_CONFIG_YAML_REMOTE_PATH = '/opt/qwrap/qwrap_config.yaml'
QWRAP_CONFIG_YAML_LOCAL_DIR   = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'qwrap-config-yaml-files')


def saveQwrapConfigYaml(apInfo):
    '''Save the AP's /opt/qwrap/qwrap_config.yaml to a local
    qwrap-config-yaml-files/ directory (created next to this script if it
    doesn't exist), named <Model>-<IP>-<MAC>.yaml (e.g.
    C-460D-10.86.205.157-E01CA7C2750F.yaml). Overwrites any existing file with
    the same name (used by --action save-qwrap-config-yaml).'''
    host                = apInfo['host']
    username, password  = _apCredentials(apInfo)
    session             = QwrapSession(host, username, password)
    try:
        model, mac = getDeviceInfo(session)
    finally:
        session.close()

    os.makedirs(QWRAP_CONFIG_YAML_LOCAL_DIR, exist_ok=True)
    localPath = os.path.join(QWRAP_CONFIG_YAML_LOCAL_DIR, f'{model}-{host}-{mac}.yaml')
    scpFromAp(host, username, password, QWRAP_CONFIG_YAML_REMOTE_PATH, localPath)


def applyQwrapConfigYaml(apInfo):
    '''Apply a previously-saved qwrap_config.yaml (see save-qwrap-config-yaml)
    back onto this AP: find the saved file by the AP's live MAC address,
    enable QWRAP config persistence (creates /opt/qwrap/qwrap_config.yaml if
    missing), SCP the saved file over it, then reboot the AP (fire-and-
    forget - does not wait for the AP to come back up).'''
    host                = apInfo['host']
    username, password  = _apCredentials(apInfo)
    session             = QwrapSession(host, username, password)
    try:
        _, mac = getDeviceInfo(session)
        matches = glob.glob(os.path.join(QWRAP_CONFIG_YAML_LOCAL_DIR, f'*-{mac}.yaml'))
        if not matches:
            raise RuntimeError(f'{host}: no saved yaml found for MAC {mac} in {QWRAP_CONFIG_YAML_LOCAL_DIR}')
        if len(matches) > 1:
            raise RuntimeError(f'{host}: multiple saved yaml files found for MAC {mac}: {matches} '
                                '- remove the stale one(s) and retry')
        localPath = matches[0]
        session.configSend('qwrap config persist', timeout=60)
        log.info(f'{host}: QWRAP config persistence enabled')
    finally:
        session.close()

    scpToAp(host, username, password, localPath, QWRAP_CONFIG_YAML_REMOTE_PATH)

    session = QwrapSession(host, username, password)
    try:
        session.rebootAp()
        log.info(f'{host}: reboot triggered (fire-and-forget)')
    finally:
        session.close()


def _apCredentials(apInfo):
    username = apInfo.get('cliUsername') or DEFAULT_CLI_USERNAME
    password = apInfo.get('cliPassword') or DEFAULT_CLI_PASSWORD
    return username, password


CERT_KEYS = ('digitalCertPath', 'privateKeyPath', 'serverCaCertPath')


def _extractCommonNameFromCert(certPath):
    '''Parse the client cert's subject commonName (CN), same as SWAT's
    securityLib.parseCertificate(), so "username" can be auto-derived instead
    of hand-entered in qwrap_config.py for eapType=="tls".'''
    certPath = os.path.expanduser(certPath)
    with open(certPath, 'r') as f:
        certData = f.read()
    cert = crypto.load_certificate(crypto.FILETYPE_PEM, certData)
    for attr in cert.get_subject().get_components():
        if attr[0].decode('utf-8') == 'CN':
            return attr[1].decode('utf-8')
    raise RuntimeError(f'No commonName (CN) found in certificate {certPath}')


def _uploadEapTlsCerts(session, host, username, password, params):
    '''For eapType=="tls" radios, SCP the local (laptop) cert paths in params to
    the AP under /root/<username>/ and rewrite params to the AP-side paths
    before the CLI command is built, mirroring CueQwrapCluster's cert upload.
    If "username" isn't set, it's auto-derived from digitalCertPath's CN
    (mirroring CueQwrapCluster.configureQwrapRadios()).'''
    if not params.get('username'):
        if not params.get('digitalCertPath'):
            raise RuntimeError(f'{host}: eapType "tls" requires "digitalCertPath" '
                                'to auto-derive "username" from its CN, or set "username" explicitly')
        params['username'] = _extractCommonNameFromCert(params['digitalCertPath'])
        log.info(f'{host}: derived username "{params["username"]}" from digitalCertPath CN')

    remoteCertDir = f'/root/{params["username"]}'
    session.rootSend(f'mkdir -p "{remoteCertDir}"')
    for key in CERT_KEYS:
        localPath = params.get(key)
        if not localPath:
            continue
        localPath = os.path.expanduser(localPath)
        fileName  = os.path.basename(localPath)
        remoteDst = f'{remoteCertDir}/{fileName}'
        scpToAp(host, username, password, localPath, remoteDst)
        params[key] = remoteDst


def _applyPersist(session, host, persistOption):
    '''If persistOption is 'enable'/'disable', send "qwrap config persist"/"no
    qwrap config persist" over the given (already-open) session before the
    caller's main action runs. persistOption=None (default) does nothing.'''
    if persistOption is None:
        return
    cmd = 'qwrap config persist' if persistOption == 'enable' else 'no qwrap config persist'
    session.configSend(cmd, timeout=60)
    log.info(f'{host}: QWRAP config persistence {persistOption}d')


def configureAp(apInfo, addClients=True, persistOption=None, clientIds=None, version=None):
    '''Configure each radio's qwrap SSID. If addClients is True (default),
    also add virtual clients, then configure portals and run portal auth/logoff
    when a nested portal dictionary is present (used by --action configure).
    Pass addClients=False to configure radios only and skip client/portal setup (used by --action radio-configure).
    If persistOption is 'enable'/'disable', toggles QWRAP config persistence
    on this AP before doing anything else (see --persist).'''
    portalItems = portalRadioItems(apInfo, clientIds=clientIds, version=version, runActions=addClients)
    radioItems = configuredRadioItems(apInfo)
    mloEnabled = getMloEnabled(apInfo)
    for radioId, params in radioItems:
        checkParams = dict(params)
        if params.get('eapType') == 'tls':
            checkParams.setdefault('username', '')  # Derived from the certificate during upload.
        buildConfigureCmd(radioId, checkParams, mloEnabled)
        if addClients:
            buildAddClientsCmd(radioId, params.get('clients', {}), mloEnabled)
    host              = apInfo['host']
    username, password = _apCredentials(apInfo)
    session           = QwrapSession(host, username, password)
    try:
        if addClients:
            validateMloIpv6(session, radioItems, mloEnabled)
        _applyPersist(session, host, persistOption)
        if radioItems:
            prepareQwrapMode(session, mloEnabled)
        clientsAdded = False
        for radioId, params in radioItems:
            if params.get('eapType') == 'tls':
                _uploadEapTlsCerts(session, host, username, password, params)
            cmd    = buildConfigureCmd(radioId, params, mloEnabled)
            output = session.configSend(cmd, timeout=120)
            if 'error' in output.lower() or 'Qwrap configured on radios' not in output:
                raise RuntimeError(f'{host} radio {radioId}: configure failed. Output:\n{output}')
            log.info(f'{host}: radio {radioId} configured (ssid={params["ssid"]!r}, security={params["security"]!r})')

            if not addClients:
                continue
            clientParams = params.get('clients')
            if not clientParams:
                log.info(f'{host}: radio {radioId} has no "clients" config, skipping client add')
                continue
            clientCmd = buildAddClientsCmd(radioId, clientParams, mloEnabled)
            if not clientCmd:
                log.info(f'{host}: radio {radioId} "clients" has no/zero count, skipping client add')
                continue
            output = session.configSend(clientCmd, timeout=300)
            if 'error' in output.lower() or 'Adding only' in output:
                raise RuntimeError(f'{host} radio {radioId}: add clients failed. Output:\n{output}')
            clientsAdded = True
            log.info(f'{host}: radio {radioId} added {clientParams["count"]} client(s)')
        if addClients and portalItems:
            checkPortalRadios(session, portalItems)
            configurePortalSettings(session, portalItems)
            if clientsAdded and any(portal['action'] == 'auth' for _, portal in portalItems):
                log.info(f'{host}: waiting {PORTAL_AUTH_DELAY} seconds before portal auth for client IP acquisition')
                time.sleep(PORTAL_AUTH_DELAY)
            runPortalClientActions(session, portalItems)
    finally:
        session.close()


def deconfigureAp(apInfo, persistOption=None):
    '''Deconfigure the radios directly (used by --action deconfigure). Mirrors
    CueApQwrap.deconfigureQwrapRadios() - no separate client removal step is
    needed first; deconfiguring a radio implicitly removes its clients. If
    persistOption is 'enable'/'disable', toggles QWRAP config persistence on
    this AP before doing anything else (see --persist).'''
    host                = apInfo['host']
    radios              = [radioId for radioId, params in apInfo.get('radios', {}).items() if params]
    username, password  = _apCredentials(apInfo)
    session             = QwrapSession(host, username, password)
    try:
        _applyPersist(session, host, persistOption)
        if not radios:
            log.info(f'{host}: no radios configured in params, skipping')
            return

        modes = getQwrapRadioModes(session)
        for mloEnabled in (False, True):
            selected = [radio for radio in radios if radio in modes and modes[radio] == mloEnabled]
            if not selected:
                continue
            radioStr = ','.join(str(radio) for radio in selected)
            cmd = f'no qwrap configure radio {radioStr}'
            if mloEnabled:
                cmd = 'no qwrap configure mlo 1'
            output = session.configSend(cmd, timeout=300)
            if 'error' in output.lower():
                raise RuntimeError(f'{host}: deconfigure failed. Output:\n{output}')
            log.info(f'{host}: deconfigured entire MLO group' if mloEnabled
                     else f'{host}: deconfigured radios {radioStr}')
    finally:
        session.close()


def addClientsOnly(apInfo, persistOption=None):
    '''Only add virtual clients per radio's "clients" config (used by --action
    client-add). Assumes each radio's qwrap SSID is already configured. If
    persistOption is 'enable'/'disable', toggles QWRAP config persistence on
    this AP before doing anything else (see --persist).'''
    radioItems = configuredRadioItems(apInfo)
    mloEnabled = getMloEnabled(apInfo)
    for radioId, params in radioItems:
        buildAddClientsCmd(radioId, params.get('clients', {}), mloEnabled)
    host                = apInfo['host']
    username, password  = _apCredentials(apInfo)
    session             = QwrapSession(host, username, password)
    try:
        validateMloIpv6(session, radioItems, mloEnabled)
        _applyPersist(session, host, persistOption)
        radios = [radio for radio, params in apInfo.get('radios', {}).items() if params]
        if radios:
            clientOperationRadios(session, radios, mloEnabled)
        for radioId, params in radioItems:
            clientParams = params.get('clients')
            if not clientParams:
                log.info(f'{host}: radio {radioId} has no "clients" config, skipping')
                continue
            clientCmd = buildAddClientsCmd(radioId, clientParams, mloEnabled)
            if not clientCmd:
                log.info(f'{host}: radio {radioId} "clients" has no/zero count, skipping')
                continue
            output = session.configSend(clientCmd, timeout=300)
            if 'error' in output.lower() or 'Adding only' in output:
                raise RuntimeError(f'{host} radio {radioId}: add clients failed. Output:\n{output}')
            log.info(f'{host}: radio {radioId} added {clientParams["count"]} client(s)')
    finally:
        session.close()


def removeClientsOnly(apInfo, persistOption=None):
    '''Only remove virtual clients on each configured radio (used by --action
    client-remove). Does NOT deconfigure the radios themselves. If
    persistOption is 'enable'/'disable', toggles QWRAP config persistence on
    this AP before doing anything else (see --persist).'''
    host                = apInfo['host']
    radios              = [radioId for radioId, params in apInfo.get('radios', {}).items() if params]
    username, password  = _apCredentials(apInfo)
    session             = QwrapSession(host, username, password)
    try:
        _applyPersist(session, host, persistOption)
        if not radios:
            log.info(f'{host}: no radios configured in params, skipping')
            return
        mloEnabled = getMloEnabled(apInfo)
        radios = clientOperationRadios(session, radios, mloEnabled)
        for radioId in radios:
            clientIds = getCurrentClientIds(session, radioId)
            if not clientIds:
                log.info(f'{host}: radio {radioId} has no clients, skipping')
                continue
            idRange = collapseRange(clientIds)
            cmd = (f'qwrap client remove id {idRange} mlo 1' if mloEnabled
                   else f'qwrap client remove id {idRange} radio {radioId}')
            output = session.configSend(cmd, timeout=300)
            if 'error' in output.lower():
                raise RuntimeError(f'{host} radio {radioId}: client remove failed. Output:\n{output}')
            log.info(f'{host}: radio {radioId} clients removed (ids {idRange})')
    finally:
        session.close()


def removeClientCount(apInfo, count, persistOption=None):
    '''Remove the last <count> virtual clients (most-recently-added first) from
    each configured radio (used by --action client-remove-count --count N),
    mirroring CueApQwrap.rmQwrapClients(). If persistOption is 'enable'/
    'disable', toggles QWRAP config persistence on this AP before doing
    anything else (see --persist).'''
    host                = apInfo['host']
    radios              = [radioId for radioId, params in apInfo.get('radios', {}).items() if params]
    username, password  = _apCredentials(apInfo)
    session             = QwrapSession(host, username, password)
    try:
        _applyPersist(session, host, persistOption)
        if not radios:
            log.info(f'{host}: no radios configured in params, skipping')
            return
        mloEnabled = getMloEnabled(apInfo)
        radios = clientOperationRadios(session, radios, mloEnabled)
        for radioId in radios:
            clientIds = getCurrentClientIds(session, radioId)
            if not clientIds:
                log.info(f'{host}: radio {radioId} has no clients, skipping')
                continue
            if len(clientIds) < count:
                raise RuntimeError(f'{host} radio {radioId}: cannot remove {count} clients, '
                                    f'only {len(clientIds)} present')
            idRange = collapseRange(sorted(clientIds)[-count:])
            cmd = (f'qwrap client remove id {idRange} mlo 1' if mloEnabled
                   else f'qwrap client remove id {idRange} radio {radioId}')
            output = session.configSend(cmd, timeout=300)
            if 'error' in output.lower():
                raise RuntimeError(f'{host} radio {radioId}: client remove failed. Output:\n{output}')
            log.info(f'{host}: radio {radioId} removed {count} client(s) (ids {idRange})')
    finally:
        session.close()


def disassociateClients(apInfo, persistOption=None):
    '''Disassociate all currently-connected virtual clients on each configured
    radio (used by --action client-disassociate), mirroring
    CueApQwrap.disassociateQwrapClients(). If persistOption is 'enable'/
    'disable', toggles QWRAP config persistence on this AP before doing
    anything else (see --persist).'''
    host                = apInfo['host']
    radios              = [radioId for radioId, params in apInfo.get('radios', {}).items() if params]
    username, password  = _apCredentials(apInfo)
    session             = QwrapSession(host, username, password)
    try:
        _applyPersist(session, host, persistOption)
        if not radios:
            log.info(f'{host}: no radios configured in params, skipping')
            return
        if any(getQwrapRadioModes(session).values()):
            raise ValueError('Client association control is not supported in MLO mode')
        for radioId in radios:
            clientIds = getCurrentClientIds(session, radioId)
            if not clientIds:
                log.info(f'{host}: radio {radioId} has no clients to disassociate, skipping')
                continue
            idRange = collapseRange(clientIds)
            output  = session.configSend(f'qwrap client disassociate radio {radioId} id {idRange}', timeout=300)
            if 'error' in output.lower():
                raise RuntimeError(f'{host} radio {radioId}: client disassociate failed. Output:\n{output}')
            log.info(f'{host}: radio {radioId} disassociated client(s) (ids {idRange})')
    finally:
        session.close()


def reassociateClients(apInfo, reAcquireIp, persistOption=None):
    '''Reassociate all currently-connected virtual clients on each configured
    radio (used by --action client-reassociate [--reacquire-ip]), mirroring
    CueApQwrap.reassociateQwrapClients(). If persistOption is 'enable'/
    'disable', toggles QWRAP config persistence on this AP before doing
    anything else (see --persist).'''
    host                = apInfo['host']
    radios              = [radioId for radioId, params in apInfo.get('radios', {}).items() if params]
    username, password  = _apCredentials(apInfo)
    session             = QwrapSession(host, username, password)
    try:
        _applyPersist(session, host, persistOption)
        if not radios:
            log.info(f'{host}: no radios configured in params, skipping')
            return
        if any(getQwrapRadioModes(session).values()):
            raise ValueError('Client association control is not supported in MLO mode')
        for radioId in radios:
            clientIds = getCurrentClientIds(session, radioId)
            if not clientIds:
                log.info(f'{host}: radio {radioId} has no clients to reassociate, skipping')
                continue
            idRange = collapseRange(clientIds)
            cmd     = f'qwrap client reassociate radio {radioId} id {idRange}'
            if reAcquireIp:
                cmd += ' restart-dhcp 1'
            output  = session.configSend(cmd, timeout=300)
            if 'error' in output.lower():
                raise RuntimeError(f'{host} radio {radioId}: client reassociate failed. Output:\n{output}')
            log.info(f'{host}: radio {radioId} reassociated client(s) (ids {idRange})')
    finally:
        session.close()


def isQwrapModeEnabled(session):
    '''Read the mode flag without requiring any radios or clients to exist.'''
    output = session.configSend('show qwrap', timeout=300)
    match = re.search(r'^\s*Qwrap Mode:\s*(On|Off)\s*$', output, re.MULTILINE | re.IGNORECASE)
    if not match:
        raise RuntimeError(f'{session.host}: could not parse QWRAP mode from "show qwrap"')
    return match.group(1).lower() == 'on'


def enableQwrapMode(apInfo):
    '''Enable QWRAP mode, close the old CLI session, and verify after reboot.
    Mirrors CueApQwrap.enableQwrapMode(waitForReboot=True).'''
    host = apInfo['host']
    username, password = _apCredentials(apInfo)
    session = QwrapSession(host, username, password)
    try:
        if isQwrapModeEnabled(session):
            log.info(f'{host}: QWRAP mode is already enabled')
            return
        try:
            output = session.configSend('qwrap', timeout=30)
        except (pexpect.EOF, pexpect.TIMEOUT):
            # Enabling QWRAP reboots the AP and can drop SSH before a prompt.
            log.debug(f'{host}: CLI interrupted while enabling QWRAP; waiting for reboot')
        else:
            if re.search(r'error|invalid|failed', output, re.IGNORECASE):
                raise RuntimeError(f'{host}: enabling QWRAP failed. Output:\n{output}')
    finally:
        session.close()

    log.info(f'{host}: waiting for AP SSH to go down')
    deadline = time.monotonic() + 120
    while True:
        try:
            with socket.create_connection((host, 22), timeout=5):
                pass
        except OSError:
            break
        if time.monotonic() >= deadline:
            raise RuntimeError(f'{host}: AP did not go down within 120 seconds after enabling QWRAP')
        time.sleep(2)

    log.info(f'{host}: waiting for AP to return with QWRAP enabled')
    deadline = time.monotonic() + 600
    lastError = None
    while time.monotonic() < deadline:
        session = None
        try:
            session = QwrapSession(host, username, password)
            if isQwrapModeEnabled(session):
                log.info(f'{host}: QWRAP mode enabled and verified after reboot')
                return
            lastError = 'QWRAP mode is still Off'
        except (OSError, RuntimeError, pexpect.ExceptionPexpect) as err:
            lastError = str(err)
        finally:
            if session is not None:
                session.close()
        time.sleep(5)
    raise RuntimeError(f'{host}: QWRAP did not become ready within 600 seconds: {lastError}')


def enableConfigPersist(apInfo):
    '''Enable QWRAP config persistence (config written to disk in real time, so
    it survives reboot) on this AP (used by --action config-persist-enable).
    Mirrors CueApQwrap.enableQwrapConfigPersistence(). Independent of radio/
    client state - typically run once, e.g. after an AP image upgrade.'''
    host                = apInfo['host']
    username, password  = _apCredentials(apInfo)
    session             = QwrapSession(host, username, password)
    try:
        session.configSend('qwrap config persist', timeout=60)
        log.info(f'{host}: QWRAP config persistence enabled')
    finally:
        session.close()


def disableConfigPersist(apInfo):
    '''Disable QWRAP config persistence (deletes saved config, stops writing to
    disk) on this AP (used by --action config-persist-disable). Mirrors
    CueApQwrap.disableQwrapConfigPersistence().'''
    host                = apInfo['host']
    username, password  = _apCredentials(apInfo)
    session             = QwrapSession(host, username, password)
    try:
        session.configSend('no qwrap config persist', timeout=60)
        log.info(f'{host}: QWRAP config persistence disabled')
    finally:
        session.close()


def runConcurrently(func, apList, actionName):
    errors = []
    with ThreadPoolExecutor(max_workers=len(apList)) as executor:
        futureToHost = {executor.submit(func, ap): ap['host'] for ap in apList}
        results = {}
        for future in as_completed(futureToHost):
            host = futureToHost[future]
            try:
                results[host] = future.result()
                log.info(f'{host}: {actionName} succeeded')
            except Exception as e:
                log.error(f'{host}: {actionName} FAILED: {e}')
                errors.append(host)
    if errors:
        log.error(f'{actionName} failed on: {errors}')
        sys.exit(1)
    return results


EPILOG = '''\
actions:
  qwrap-enable              Enable QWRAP mode if needed, wait for reboot, and verify mode
  configure                 Configure radios, add clients, then configure/authenticate portals when present
  portal-configure          Apply nested portal settings only (internal/external)
  portal-auth               Authenticate current/selected portal clients
  portal-logoff             Log off current/selected portal clients
  deconfigure               Remove clients and deconfigure radios (full teardown)
  radio-configure           Configure radios only, skip adding clients
  client-add                Add clients only (radios must already be configured)
  client-remove             Remove all clients only, radios stay configured
  client-remove-count       Remove last N clients only, requires --count N
  client-disassociate       Disassociate all currently-connected clients
  client-reassociate        Reassociate all currently-connected clients, optionally with --reacquire-ip
  config-persist-enable     Enable QWRAP config persistence (survives reboot), typically run once after an AP image upgrade
  config-persist-disable    Disable QWRAP config persistence (deletes saved config, stops writing to disk)
  save-qwrap-config-yaml    Save /opt/qwrap/qwrap_config.yaml from each AP to ./qwrap-config-yaml-files/<Model>-<IP>-<MAC>.yaml
  apply-qwrap-config-yaml   Apply a saved yaml (matched by the AP's live MAC) back to /opt/qwrap/qwrap_config.yaml on the AP, then reboot (fire-and-forget)

examples:
  python3 qwrap-manager.py --action portal-configure --ap 10.86.205.91
  python3 qwrap-manager.py --action portal-auth --ap 10.86.205.91 --client-ids 1,4-8,28 --version 6
  python3 qwrap-manager.py --action portal-logoff --ap 10.86.205.91
  python3 qwrap-manager.py --action qwrap-enable
  python3 qwrap-manager.py --action qwrap-enable --ap 10.86.205.157
  python3 qwrap-manager.py --action configure
  python3 qwrap-manager.py --action deconfigure
  python3 qwrap-manager.py --action configure --ap 10.86.205.157,10.86.205.158
  python3 qwrap-manager.py --action radio-configure --ap 10.86.205.157
  python3 qwrap-manager.py --action client-add --ap 10.86.205.157
  python3 qwrap-manager.py --action client-remove --ap 10.86.205.157
  python3 qwrap-manager.py --action client-remove-count --count 2
  python3 qwrap-manager.py --action client-remove-count --count 2 --ap 10.86.205.157
  python3 qwrap-manager.py --action client-disassociate
  python3 qwrap-manager.py --action client-reassociate
  python3 qwrap-manager.py --action client-reassociate --reacquire-ip
  python3 qwrap-manager.py --action config-persist-enable
  python3 qwrap-manager.py --action config-persist-enable --ap 10.86.205.157
  python3 qwrap-manager.py --action config-persist-disable
  python3 qwrap-manager.py --action configure --config-persist enable
  python3 qwrap-manager.py --action deconfigure --config-persist disable --ap 10.86.205.157
  python3 qwrap-manager.py --action save-qwrap-config-yaml
  python3 qwrap-manager.py --action save-qwrap-config-yaml --ap 10.86.205.157
  python3 qwrap-manager.py --action apply-qwrap-config-yaml
  python3 qwrap-manager.py --action apply-qwrap-config-yaml --ap 10.86.205.157
  python3 qwrap-manager.py --action configure --debug
'''


class _HelpFormatter(argparse.RawDescriptionHelpFormatter):
    def __init__(self, prog):
        super().__init__(prog, max_help_position=50, width=200)


def parseArgs():
    parser = argparse.ArgumentParser(
        prog='qwrap-manager.py',
        usage=argparse.SUPPRESS,
        description=__doc__,
        epilog=EPILOG,
        formatter_class=_HelpFormatter,
        add_help=False,
    )

    required = parser.add_argument_group('required arguments')
    required.add_argument('--action', required=True,
                           choices=['qwrap-enable', 'configure', 'deconfigure', 'radio-configure', 'client-add', 'client-remove',
                                    'client-remove-count', 'client-disassociate', 'client-reassociate',
                                    'portal-configure', 'portal-auth', 'portal-logoff',
                                    'config-persist-enable', 'config-persist-disable',
                                    'save-qwrap-config-yaml', 'apply-qwrap-config-yaml'],
                           help='Action to perform on the target AP(s) (see "actions" below)')

    optional = parser.add_argument_group('optional arguments')
    optional.add_argument('-h', '--help', action='help', help='show this help message and exit')
    optional.add_argument('--ap', metavar='HOST[,HOST...]', default=None,
                           help='Comma-separated list of AP host/IPs to target instead of all APs in AP_LIST')
    optional.add_argument('--count', type=int, default=None, metavar='N',
                           help='Number of last-added clients to remove per radio (required for --action client-remove-count --count N')
    optional.add_argument('--reacquire-ip', action='store_true',
                           help='Re-acquire an IP address on reassociate (only used with --action client-reassociate --reacquire-ip)')
    optional.add_argument('--config-persist', choices=['enable', 'disable'], default=None,
                           help='Toggle QWRAP config persistence on each targeted AP before running --action (same session)')
    optional.add_argument('--client-ids', type=portalClientIdsArgument, default=None, metavar='IDS',
                           help='Portal client IDs/ranges, e.g. 1,4-8,28; overrides portal.clientIds')
    optional.add_argument('--version', type=int, choices=[4, 6], default=None,
                           help='Portal IP version; overrides portal.version and clients.ipv4/ipv6')
    optional.add_argument('--debug', action='store_true',
                           help='Enable debug logging (raw CLI/scp output, per-command detail)')

    args = parser.parse_args()

    if args.client_ids is not None or args.version is not None:
        if args.action not in ('configure', 'portal-auth', 'portal-logoff'):
            parser.error('--client-ids/--version are only valid with configure, portal-auth or portal-logoff')

    if args.action == 'client-remove-count':
        if args.count is None:
            parser.error('--action client-remove-count requires --count N')
        if not 1 <= args.count <= 28:
            parser.error(f'--count must be 1-28 (got {args.count})')
    elif args.count is not None:
        parser.error('--count is only valid with --action client-remove-count')

    if args.reacquire_ip and args.action != 'client-reassociate':
        parser.error('--reacquire-ip is only valid with --action client-reassociate')

    if args.config_persist is not None and args.action in ('qwrap-enable', 'config-persist-enable', 'config-persist-disable'):
        parser.error('--config-persist is not valid with --action qwrap-enable/config-persist-enable/config-persist-disable')

    return args


def resolveApList(args):
    if not AP_LIST:
        log.error('AP_LIST in the config file is empty. Nothing to do.')
        sys.exit(1)

    if not args.ap:
        return AP_LIST

    requestedHosts = {h.strip() for h in args.ap.split(',') if h.strip()}
    apByHost       = {ap['host']: ap for ap in AP_LIST}
    missingHosts   = requestedHosts - apByHost.keys()
    if missingHosts:
        log.error(f'Host(s) not found in config file AP_LIST: {sorted(missingHosts)}')
        sys.exit(1)

    apList = [apByHost[host] for host in requestedHosts]
    log.info(f'Targeting {len(apList)} AP(s): {[ap["host"] for ap in apList]}')
    return apList


def main():
    args = parseArgs()

    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)

    loadConfig()
    apList = resolveApList(args)

    if args.action == 'qwrap-enable':
        runConcurrently(enableQwrapMode, apList, 'qwrap-enable')
    elif args.action == 'configure':
        runConcurrently(lambda apInfo: configureAp(apInfo, persistOption=args.config_persist,
                                               clientIds=args.client_ids, version=args.version), apList, 'configure')
    elif args.action in ('portal-configure', 'portal-auth', 'portal-logoff'):
        portalAction = args.action.split('-', 1)[1]
        runConcurrently(lambda apInfo: portalAp(apInfo, portalAction, clientIds=args.client_ids,
                                               version=args.version, persistOption=args.config_persist),
                         apList, args.action)
    elif args.action == 'deconfigure':
        runConcurrently(lambda apInfo: deconfigureAp(apInfo, persistOption=args.config_persist), apList, 'deconfigure')
    elif args.action == 'radio-configure':
        runConcurrently(lambda apInfo: configureAp(apInfo, addClients=False, persistOption=args.config_persist),
                         apList, 'radio-configure')
    elif args.action == 'client-add':
        runConcurrently(lambda apInfo: addClientsOnly(apInfo, persistOption=args.config_persist), apList, 'client-add')
    elif args.action == 'client-remove':
        runConcurrently(lambda apInfo: removeClientsOnly(apInfo, persistOption=args.config_persist),
                         apList, 'client-remove')
    elif args.action == 'client-remove-count':
        runConcurrently(lambda apInfo: removeClientCount(apInfo, args.count, persistOption=args.config_persist),
                         apList, 'client-remove-count')
    elif args.action == 'client-disassociate':
        runConcurrently(lambda apInfo: disassociateClients(apInfo, persistOption=args.config_persist),
                         apList, 'client-disassociate')
    elif args.action == 'client-reassociate':
        runConcurrently(lambda apInfo: reassociateClients(apInfo, args.reacquire_ip, persistOption=args.config_persist),
                         apList, 'client-reassociate')
    elif args.action == 'config-persist-enable':
        runConcurrently(enableConfigPersist, apList, 'config-persist-enable')
    elif args.action == 'config-persist-disable':
        runConcurrently(disableConfigPersist, apList, 'config-persist-disable')
    elif args.action == 'save-qwrap-config-yaml':
        runConcurrently(saveQwrapConfigYaml, apList, 'save-qwrap-config-yaml')
    elif args.action == 'apply-qwrap-config-yaml':
        runConcurrently(applyQwrapConfigYaml, apList, 'apply-qwrap-config-yaml')


if __name__ == '__main__':
    main()
