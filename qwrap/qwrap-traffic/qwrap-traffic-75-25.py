#!/usr/bin/env python3
"""
Configure WifiAgent Qwrap traffic using granular AP_CONFIG or --default mass settings.
ClientOp sessions randomly use HTTP/HTTPS/QUICT/TCPT; FileOp uses FTP/SFTP/TFTP.
Transfers use 75% download / 25% upload probability. Active hours rotate hourly;
idle hours are silent. Daywise variation is independently configured per mode.

Usage: python3 qwrap-traffic-75-25.py [--default] [--ap HOST[,HOST...]] [--dry-run]
"""

import argparse
import hashlib
import json
import logging
import os
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

import urllib3
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Mass mode is used ONLY with --default. 0 clients skips a radio.
DEFAULT_BAND_CFG = {
    "RADIO_2_4G_CLIENTS": 28,
    "RADIO_5G_CLIENTS": 28,
    "RADIO_6G_CLIENTS": 28,
    "fileop_count": 5,
    "clientop_count": 3,
    "ip_mode": "ipv6",
    "target_type": "hostname",
    "active_percent": 75,
    "daywise_variation": 1,  # 0 = repeat daily on same time; 
                             # 1 = vary by time on weekday; 
                             # "off" disables scheduling and ignores ACTIVE_PERCENT: all clients run continuously.
}

AP_IPS: list[str] = [
#S1 qwrap:
'10.86.205.122',
'10.86.204.204',
'10.86.205.60',
'10.86.205.223',
'10.86.204.227',
'10.86.205.165',
# For S2 QWRAP
'10.86.205.82',
'10.86.205.240',
'10.86.205.157',
'10.86.205.90',
'10.86.205.88',
'10.86.205.49',
# For S3 Qwrap - ABZ
'10.87.169.175',
'10.87.169.130',
'10.87.169.87',
'10.87.169.17',
'10.87.169.113',
'10.87.169.112',
'10.87.169.243'
]

# --- AP inventory -------------------------------------------------------------
#
# Per-AP, per-band configuration.
# Each radio entry fully controls its own veth count + session counts + IP settings.
#
#   radio 0 -> 2.4 GHz   radio 1 -> 5 GHz   radio 2 -> 6 GHz
#   veth_count     : how many veth_in_<radio>_* interfaces to configure (1..28, clamped to MAX_VETH_PER_RADIO)
#   fileop_count   : number of FileOp sessions per active (non-idle) veth interface
#   clientop_count : number of ClientOp (HTTP/HTTPS/QUICT/TCPT) sessions per active veth interface
#   ip_mode        : "ipv4" | "ipv6" | "dual" (lowercase only)
#   target_type    : "hostname" | "ip"
#
# "active_percent": , (optional, per-AP): % of this AP's virtual clients that are
# active. Falls back to ACTIVE_PERCENT (below) if omitted.
#
# "schedule_group": , (optional, per-AP, int): which active-hour rotation
# starting-point this AP uses. APs sharing the same schedule_group get
# IDENTICAL active-hour schedules for their same-index clients; APs with
# different schedule_group values get different schedules. If omitted, it's
# auto-derived from the AP's own IP, so every AP differs by default — set it
# explicitly only if you want specific APs to mirror (or deliberately differ
# from) each other.
#
# ─── Blank skeleton — copy/paste this per AP and fill in the values ─────
# Add/remove radio lines (0/1/2) as needed; an omitted radio is skipped.
# Copy from here and paste it:
#
#     "ap_ip": {
#         "active_percent": ,
#         "schedule_group": ,
#         "bands": {
#             0: {"veth_count": , "fileop_count": , "clientop_count": , "ip_mode": "", "target_type": ""},
#             1: {"veth_count": , "fileop_count": , "clientop_count": , "ip_mode": "", "target_type": ""},
#             2: {"veth_count": , "fileop_count": , "clientop_count": , "ip_mode": "", "target_type": ""},
#         },
#     },
#
AP_CONFIG: dict[str, dict] = {
   "10.87.169.175": {
        "active_percent": 20,
        "bands": {
            # 0: {"veth_count": , "fileop_count": , "clientop_count": , "ip_mode": "", "target_type": ""},
            # 1: {"veth_count": , "fileop_count": , "clientop_count": , "ip_mode": "", "target_type": ""},
            2: {"veth_count": 28, "fileop_count": 2, "clientop_count": 2, "ip_mode": "ipv6", "target_type": "hostname"},
        },
    },

   "10.87.169.130": {
        "active_percent": 8,
        "bands": {
            0: {"veth_count": 28, "fileop_count": 1, "clientop_count": 2, "ip_mode": "ipv6", "target_type": "hostname"},
            1: {"veth_count": 28, "fileop_count": 2, "clientop_count": 2, "ip_mode": "ipv6", "target_type": "hostname"},
            2: {"veth_count": 28, "fileop_count": 2, "clientop_count": 3, "ip_mode": "ipv6", "target_type": "hostname"},
        },
    },

    "10.87.169.87": {
        "active_percent": 20,
        "bands": {
            # 0: {"veth_count": , "fileop_count": , "clientop_count": , "ip_mode": "", "target_type": ""},
            # 1: {"veth_count": , "fileop_count": , "clientop_count": , "ip_mode": "", "target_type": ""},
            2: {"veth_count": 28, "fileop_count": 2, "clientop_count": 2, "ip_mode": "ipv6", "target_type": "hostname"},
        },
    },

    "10.87.169.17": {
        "active_percent": 8,
        "bands": {
            0: {"veth_count": 28, "fileop_count": 1, "clientop_count": 2, "ip_mode": "ipv6", "target_type": "ip"},
            1: {"veth_count": 28, "fileop_count": 2, "clientop_count": 2, "ip_mode": "ipv6", "target_type": "ip"},
            2: {"veth_count": 28, "fileop_count": 2, "clientop_count": 3, "ip_mode": "ipv6", "target_type": "ip"},
        },
    },

    "10.87.169.113": {
        "active_percent": 8,
        "bands": {
            0: {"veth_count": 28, "fileop_count": 1, "clientop_count": 2, "ip_mode": "ipv6", "target_type": "ip"},
            1: {"veth_count": 28, "fileop_count": 2, "clientop_count": 2, "ip_mode": "ipv6", "target_type": "ip"},
            2: {"veth_count": 28, "fileop_count": 2, "clientop_count": 3, "ip_mode": "ipv6", "target_type": "ip"},
        },
    },

    "10.87.169.112": {
        "active_percent": 8,
        "bands": {
            0: {"veth_count": 28, "fileop_count": 1, "clientop_count": 2, "ip_mode": "ipv6", "target_type": "hostname"},
            1: {"veth_count": 28, "fileop_count": 2, "clientop_count": 2, "ip_mode": "ipv6", "target_type": "hostname"},
            2: {"veth_count": 28, "fileop_count": 2, "clientop_count": 3, "ip_mode": "ipv6", "target_type": "hostname"},
        },
    },

    "10.87.169.243": {
        "active_percent": 8,
        "bands": {
            0: {"veth_count": 28, "fileop_count": 1, "clientop_count": 2, "ip_mode": "ipv6", "target_type": "hostname"},
            1: {"veth_count": 28, "fileop_count": 2, "clientop_count": 2, "ip_mode": "ipv6", "target_type": "hostname"},
            2: {"veth_count": 28, "fileop_count": 2, "clientop_count": 3, "ip_mode": "ipv6", "target_type": "hostname"},
        },
    },
}

MAX_VETH_PER_RADIO = 28

DISCOVERY_URLS: dict[str, str] = {
    "10.87": "http://pune-abz-traffic-enpoint.dt1.wifi.arista.cloud/api/discovery",
    "10.86": "http://pune-traffic-enpoint.dt1.wifi.arista.cloud/api/discovery",
    "10.85": "http://blr-traffic-endpoint.dt1.wifi.arista.cloud/api/discovery",
    "10.81": "http://hq-traffic-endpoint.dt1.wifi.arista.cloud/api/discovery",
    "10.76": "http://hq-traffic-endpoint.dt1.wifi.arista.cloud/api/discovery",
}

WIFIAGENT_PORT = 8083
TIMEOUT = 60

# --- Virtual-client selection -------------------------------------------------
# Granular mode uses AP_CONFIG; mass mode uses DEFAULT_BAND_CFG.

# Default percentage of virtual clients that are active at any time (0-100),
# used for any AP whose AP_CONFIG entry doesn't set its own "active_percent".
# Active clients are spread evenly across the client list.
ACTIVE_PERCENT = 75

# Whether each client's active/idle hours differ from one day of the week to
# the next, on top of the existing hourly rotation:
#   1 ->   each client gets a DIFFERENT active-hour pattern per weekday (e.g.
#          client-5 active at 1pm/4pm on Monday, but 2am/6am on Tuesday) while
#          still keeping active_percent% of clients active at any given hour.
#   0 ->   each client repeats the SAME active-hour pattern every day of the
#          week (classic weekly-recurring schedule — Mon through Sun identical
#          for a given client); only the hour-of-day rotation applies.
#  "off"   disables scheduling and ignores ACTIVE_PERCENT: all clients run continuously.
SEND_DAYWISE_VARIATION = 1


# --- Traffic pools ------------------------------------------------------------

DSCP_VALUES  = [0, 10, 26, 34, 46]
PACKET_SIZES = [64, 128, 256, 512, 1024, 1280, 1400, 1500, 2048, 4096, 9000]
FILE_SIZES   = [25, 50, 75, 100, 125]
DATA_SIZES   = [25, 50, 75, 100, 125]
FILE_IVALS   = [300, 450, 600, 900]
CLIENT_IVALS = [180, 300, 450, 600, 750]
CONN_IVALS   = [0, 30, 60, 120, 300]

# Configured active-hour window (all 24 hours by default). The active_percent split is applied PER HOUR
# and rotated round-robin across clients AND across days of the week (see
# _client_hour_schedule below), so at any single hour active_percent% of clients
# run full traffic while the rest are idle — and which specific clients are
# idle/active changes every hour AND differs from one weekday to the next, so
# every client gets a turn at full traffic over the course of the run.
HOURS_BASE = list(range(0, 24))  # use list(range(9, 21)) for 9AM-9PM

###############################################################################################################################################################################################
###############################################################################################################################################################################################
###############################################################################################################################################################################################
# --- Logging --------------------------------------------------------------------
#
# interleaved output from multiple APs (concurrent push) is easy to tell apart
# a dark-mode terminal background) assigned in AP_CONFIG order, so the same AP
# output automatically when stdout isn't a terminal (e.g. piped to a file),

_log_handler = logging.StreamHandler()
_log_handler.setFormatter(logging.Formatter(
    fmt="%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%H:%M:%S"))
logging.basicConfig(level=logging.INFO, handlers=[_log_handler])
log = logging.getLogger("traffic_config")

# --- HTTP session (shared) ----------------------------------------------------

def _make_http_session() -> requests.Session:
    s = requests.Session()
    retry = Retry(total=3, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504])
    s.mount("http://",  HTTPAdapter(max_retries=retry))
    s.mount("https://", HTTPAdapter(max_retries=retry))
    return s

_HTTP = _make_http_session()


def _api_post(ap_ip: str, path: str, body: dict) -> tuple[bool, str]:
    url = f"http://{ap_ip}:{WIFIAGENT_PORT}{path}"
    try:
        r = _HTTP.post(url, json=body, timeout=TIMEOUT)
    except Exception as exc:
        return False, f"request error: {exc}"
    text = (r.text or "").strip()
    if 200 <= r.status_code < 300 and not text:
        return True, f"HTTP {r.status_code} (empty body)"
    try:
        data = r.json()
    except ValueError:
        return 200 <= r.status_code < 300, f"HTTP {r.status_code}: {text[:300]!r}"
    if not isinstance(data, dict):
        return False, f"HTTP {r.status_code}: expected JSON object, got {type(data).__name__}"
    if 200 <= r.status_code < 300 and data.get("status") == "success":
        return True, "success"
    if 200 <= r.status_code < 300 and "status" not in data:
        return True, f"HTTP {r.status_code} (no status field)"
    return False, f"HTTP {r.status_code}: {data.get('message') or repr(data)}"


# --- Discovery ----------------------------------------------------------------

def _discovery_url_for(ap_ip: str) -> str | None:
    for prefix, url in DISCOVERY_URLS.items():
        if ap_ip.startswith(prefix + "."):
            return url
    return None


def fetch_endpoints(discovery_url: str) -> dict:
    """
    Returns dual-stack endpoint pool:
      { "v4": { "hostname": { "ftp":[], "sftp":[], "tftp":[], "quic":[], "tcp":[] },
                "ip":       { ... } },
        "v6": { "hostname": { ... }, "ip": { ... } } }
    """
    log.info("Fetching endpoints from %s", discovery_url)
    try:
        r = _HTTP.get(discovery_url, timeout=TIMEOUT, verify=False)
        r.raise_for_status()
        raw = r.json()
    except Exception as exc:
        log.error("Discovery failed for %s: %s", discovery_url, exc)
        sys.exit(1)

    containers = raw.get("containers", []) if isinstance(raw, dict) else []
    if not containers:
        log.error("Discovery response missing 'containers' array")
        sys.exit(1)

    _protos = ["ftp", "sftp", "tftp", "quic", "tcp", "http", "https"]
    pools: dict = {
        ver: {ttype: {p: [] for p in _protos} for ttype in ("hostname", "ip")}
        for ver in ("v4", "v6")
    }

    for box in containers:
        def _ports(key: str) -> list[int]:
            return (box.get(key) or {}).get("ports") or []
        def _creds(key: str) -> tuple[str, str]:
            creds = (box.get(key) or {}).get("credentials") or {}
            return creds.get("username", ""), creds.get("password", "")

        v4_hn = [h for h in (box.get("ipv4_hostnames") or []) if ":" not in h]
        v4_ip = [h for h in (box.get("ipv4") or [])          if ":" not in h]
        v6_hn = box.get("ipv6_hostnames") or []
        v6_ip = box.get("ipv6") or []

        ftp_u,  ftp_p  = _creds("FTP")
        sftp_u, sftp_p = _creds("SFTP")

        for ver, hn_list, ip_list in [("v4", v4_hn, v4_ip), ("v6", v6_hn, v6_ip)]:
            for ttype, hosts in [("hostname", hn_list), ("ip", ip_list)]:
                for host in hosts:
                    for port in _ports("FTP"):
                        pools[ver][ttype]["ftp"].append(
                            {"host": host, "port": str(port),
                             "username": ftp_u or "anonymous", "password": ftp_p or "anonymous"})
                    if sftp_u and sftp_p:
                        for port in _ports("SFTP"):
                            pools[ver][ttype]["sftp"].append(
                                {"host": host, "port": str(port),
                                 "username": sftp_u, "password": sftp_p})
                    for port in _ports("TFTP"):
                        pools[ver][ttype]["tftp"].append({"host": host, "port": str(port)})
                    for port in _ports("QUICT"):
                        pools[ver][ttype]["quic"].append({"host": host, "port": str(port)})
                    for port in _ports("TCPT"):
                        pools[ver][ttype]["tcp"].append({"host": host, "port": str(port)})
                    for proto in ("http", "https"):
                        for port in _ports(proto.upper()):
                            url_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
                            pools[ver][ttype][proto].append({"base_url": f"{proto}://{url_host}:{port}"})

    log.info("Endpoint pool sizes:")
    for ver in ("v4", "v6"):
        for ttype in ("hostname", "ip"):
            counts = {p: len(pools[ver][ttype][p]) for p in _protos}
            log.info("  %s/%-8s  %s", ver, ttype, counts)
    return pools


# --- Schedule helpers ---------------------------------------------------------

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# Stride (in client-index units) used to shift the rotation's starting point
# from one day to the next, so a client's active hours differ day-to-day
# instead of repeating the same hour pattern every day of the week. Any value
# that isn't a small divisor of typical client counts works; 37 is just an
# arbitrary prime-ish choice for good spread.
DAY_PHASE_STRIDE = 37

# Stride (in client-index units) used to shift the rotation's starting point
# from one AP's "schedule_group" to the next, so two APs with different
# schedule_group values get different active-hour patterns even when they
# have identical veth/active_percent config. Same spread idea as
# DAY_PHASE_STRIDE, just a different prime-ish constant to avoid the two
# shifts canceling each other out.
AP_PHASE_STRIDE = 53


def _default_schedule_group(ap_ip: str) -> int:
    """
    Stable per-AP default for `schedule_group` when an AP's config doesn't set
    one explicitly. Derived from the AP's IP/host string (not from dict order
    or any other address), so every AP gets a different schedule out of the
    box, but the value is deterministic across runs for the same AP.
    """
    return int(hashlib.md5(ap_ip.encode()).hexdigest(), 16) % 10_000


def _get_schedule(day_hours: dict[str, list[int]]) -> dict:
    """Build the weekdays_schedule dict from a per-day {day_name: [hours]} map."""
    return {day: {h: True for h in hours} for day, hours in day_hours.items()}


def _active_count_per_hour(n_clients: int, active_percent: int) -> int:
    """How many clients may be concurrently active at any single hour, given active_percent."""
    if n_clients <= 0:
        return 0
    return round(n_clients * active_percent / 100)


def _is_active_this_hour(
    global_idx: int, day_idx: int, hour_idx: int, n_clients: int, active_count: int,
    schedule_group: int = 0, daywise_variation: int | str = SEND_DAYWISE_VARIATION,
) -> bool:
    """
    Round-robin rotation: the "active" window of `active_count` client indices
    shifts by `active_count` positions every hour, so a different slice of
    clients is active each hour while the concurrently-active COUNT stays fixed
    (this is what keeps the idle/active ratio correct at any point in time).
    `day_idx` additionally phase-shifts the rotation's starting point per day
    of the week (only when daywise_variation=1), so the same client's
    active hours vary day-to-day instead of repeating identically every day.
    `schedule_group` phase-shifts the rotation's starting point per AP, so two
    APs with different schedule_group values don't produce identical
    schedules for their same-index clients (same mechanism as the day-of-week
    shift, just keyed by AP instead of by day).
    """
    if active_count <= 0 or n_clients <= 0:
        return False
    if active_count >= n_clients:
        return True
    day_phase = (day_idx * DAY_PHASE_STRIDE) % n_clients if daywise_variation else 0
    ap_phase  = (schedule_group * AP_PHASE_STRIDE) % n_clients
    start = (ap_phase + day_phase + hour_idx * active_count) % n_clients
    return (global_idx - start) % n_clients < active_count


def _client_hour_schedule(
    global_idx: int, n_clients: int, active_percent: int, schedule_group: int = 0, daywise_variation: int | str = SEND_DAYWISE_VARIATION,
) -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    """
    Returns (active_by_day, idle_by_day) — dict[day_name -> hours (from
    HOURS_BASE)] this client is active vs idle, per the rotating active_percent
    schedule for this run. Both the hour-of-day AND the day-of-week rotation
    vary, so a client's active hours differ across Mon/Tue/Wed/... instead of
    repeating the same pattern every day. `schedule_group` additionally
    differentiates the schedule across APs (see `_is_active_this_hour`).
    """
    active_count = _active_count_per_hour(n_clients, active_percent)
    active_by_day: dict[str, list[int]] = {}
    idle_by_day: dict[str, list[int]] = {}
    for day_idx, day in enumerate(DAY_NAMES):
        active_hours: list[int] = []
        idle_hours: list[int] = []
        for hour_idx, hour in enumerate(HOURS_BASE):
            if _is_active_this_hour(global_idx, day_idx, hour_idx, n_clients, active_count, schedule_group, daywise_variation):
                active_hours.append(hour)
            else:
                idle_hours.append(hour)
        active_by_day[day] = active_hours
        idle_by_day[day]   = idle_hours
    return active_by_day, idle_by_day


def _rotation_coverage_ok(
    n_clients: int, active_percent: int, schedule_group: int = 0,
    daywise_variation: int | str = SEND_DAYWISE_VARIATION,
) -> bool:
    """Check actual weekly coverage; zero percent deliberately leaves everyone idle."""
    if daywise_variation == "off" or active_percent == 0:
        return True
    return all(any(_client_hour_schedule(i, n_clients, active_percent,
                                        schedule_group, daywise_variation)[0].values())
               for i in range(n_clients))


# --- IP version resolution ----------------------------------------------------

def _normalize_ip_mode(ip_mode: str) -> str:
    """Validate lowercase configuration; API conversion happens in _resolve_version."""
    modes = ("ipv4", "ipv6", "dual")
    if not isinstance(ip_mode, str) or ip_mode not in modes:
        raise ValueError("ip_mode must be ipv4, ipv6 or dual (lowercase only)")
    return ip_mode


def _resolve_version(band_ip_mode: str) -> str:
    """Convert lowercase input to the canonical API IP version per session."""
    band_ip_mode = _normalize_ip_mode(band_ip_mode)
    if band_ip_mode == "dual":
        return random.choice(["IPv4", "IPv6"])
    return {"ipv4": "IPv4", "ipv6": "IPv6"}[band_ip_mode]


def _pool_key(version: str) -> str:
    return "v4" if version == "IPv4" else "v6"


# --- Random helpers -----------------------------------------------------------

def _rnd_dscp()  -> int: return random.choice(DSCP_VALUES)
def _rnd_pkt()   -> int: return random.choice(PACKET_SIZES)
def _rnd_fsize() -> int: return random.choice(FILE_SIZES)
def _rnd_dsize() -> int: return random.choice(DATA_SIZES)
def _rnd_fival() -> int: return random.choice(FILE_IVALS)
def _rnd_cival() -> int: return random.choice(CLIENT_IVALS)
def _rnd_conn()  -> int: return random.choice(CONN_IVALS)


# --- Session builders ---------------------------------------------------------




def _clientop_pool(endpoints: dict, band_cfg: dict) -> tuple[dict, str]:
    """Resolve (pool, version) for a clientop session, falling back to v4 if empty."""
    version = _resolve_version(band_cfg["ip_mode"])
    ver_key = _pool_key(version)
    target_type = band_cfg["target_type"]
    pool = endpoints[ver_key][target_type]
    if not any(pool[p] for p in ("http", "https", "quic", "tcp")):
        pool, version = endpoints["v4"][target_type], "IPv4"
    return pool, version


def _build_http_session(interface: str, proto: str, ep: dict, version: str, schedule: dict) -> dict:
    op       = random.choices(["download", "upload"], weights=[0.75, 0.25])[0]
    http_op  = "POST" if op == "upload" else "GET"
    url_path = "/wifiagent/upload" if op == "upload" else "/wifiagent/download"
    fsize    = _rnd_fsize()
    pkt      = _rnd_pkt()
    if op == "download":
        filename = f"wifiagent_download_{fsize}MB_{pkt}PS.txt"
    else:
        filename = f"wifiagent_upload_{fsize}MB_{pkt}PS_{random.randint(100000, 999999)}.txt"

    return {
        "status":             "enable",
        "traffictype":        proto.upper(),
        "host":               ep["base_url"] + url_path,
        "operation":          http_op,
        "filename":           filename,
        "interval":           _rnd_cival(),
        "datasize":           fsize,
        "packetsize":         pkt,
        "connectioninterval": _rnd_conn(),
        "network":            version,
        "dscpvalue":          _rnd_dscp(),
        "interface":          interface,
        "traffic_schedule":   schedule,
    }

def build_clientop_sessions(
    interface: str, endpoints: dict, band_cfg: dict, schedule: dict,
) -> list[dict]:
    """Build band_cfg["clientop_count"] ClientOp sessions — randomly HTTP, HTTPS, QUICT or TCPT."""
    sessions: list[dict] = []
    for _ in range(band_cfg["clientop_count"]):
        pool, version = _clientop_pool(endpoints, band_cfg)
        available = [p for p in ("http", "https", "quic", "tcp") if pool[p]]
        if not available:
            log.warning("No HTTP/HTTPS/QUICT/TCPT endpoints; skipping one clientop session for %s", interface)
            continue

        proto       = random.choice(available)
        ep          = random.choice(pool[proto])
        if proto in ("http", "https"):
            sessions.append(_build_http_session(interface, proto, ep, version, schedule))
            continue
        traffictype = "QUICT" if proto == "quic" else "TCPT"

        sessions.append({
            "status":             "enable",
            "traffictype":        traffictype,
            "host":               ep["host"],
            "port":               ep["port"],
            "operation":          random.choices(["download", "upload"], weights=[0.75, 0.25])[0],
            "interval":           _rnd_cival(),
            "datasize":           _rnd_dsize(),
            "packetsize":         _rnd_pkt(),
            "connectioninterval": _rnd_conn(),
            "network":            version,
            "dscpvalue":          _rnd_dscp(),
            "interface":          interface,
            "filename":           "",
            "username":           "",
            "password":           "",
            "useragent":          "",
            "payload":            "",
            "traffic_schedule":   schedule,
        })
    return sessions


def _fileop_pool(endpoints: dict, band_cfg: dict) -> tuple[dict, str]:
    """Resolve (pool, version) for a fileop session, falling back to v4 if empty."""
    version = _resolve_version(band_cfg["ip_mode"])
    ver_key = _pool_key(version)
    target_type = band_cfg["target_type"]
    pool = endpoints[ver_key][target_type]
    if not any(pool[p] for p in ("sftp", "ftp", "tftp")):
        pool, version = endpoints["v4"][target_type], "IPv4"
    return pool, version


def build_fileop_sessions(
    interface: str, endpoints: dict, band_cfg: dict, schedule: dict,
) -> list[dict]:
    """Build band_cfg["fileop_count"] FileOp sessions — randomly sftp/ftp/tftp."""
    sessions: list[dict] = []
    for _ in range(band_cfg["fileop_count"]):
        pool, version = _fileop_pool(endpoints, band_cfg)
        available = [p for p in ("sftp", "ftp", "tftp") if pool[p]]
        if not available:
            log.warning("No fileop endpoints; skipping one fileop session for %s", interface)
            continue

        proto    = random.choice(available)
        ep       = random.choice(pool[proto])

        session: dict = {
            "status":           "enable",
            "traffictype":      proto,
            "host":             ep["host"],
            "operation":        random.choices(["download", "upload"], weights=[0.75, 0.25])[0],
            "filesize":         _rnd_fsize(),
            "packetsize":       _rnd_pkt(),
            "interval":         _rnd_fival(),
            "network":          version,
            "dscpvalue":        _rnd_dscp(),
            "interface":        interface,
            "traffic_schedule": schedule,
        }
        if proto == "tftp":
            session["port"] = ep["port"]
            session["mode"] = "octet"
        else:
            session["port"]     = ep["port"]
            session["username"] = ep["username"]
            session["password"] = ep["password"]
        sessions.append(session)
    return sessions


# --- Per-AP payload assembly --------------------------------------------------




def build_ap_payloads(
    clients: list[dict], endpoints: dict, ap_bands: dict, active_percent: int = ACTIVE_PERCENT,
    schedule_group: int = 0, daywise_variation: int | str = SEND_DAYWISE_VARIATION,
) -> tuple[dict | None, dict | None, dict]:
    """Build active-hour sessions, or unscheduled sessions for all clients with "off"."""
    scheduling_off = daywise_variation == "off"
    all_fileop, all_client = [], []
    stats = {"active_count_per_hour": len(clients) if scheduling_off else _active_count_per_hour(len(clients), active_percent),
             "uncovered": 0, "total": len(clients), "fileop_by_radio": {},
             "clientop_by_radio": {}, "active_by_radio": {}}
    for client in clients:
        schedule = {}  # Original traffic scripts use an empty dict for continuous traffic.
        if not scheduling_off:
            active, _ = _client_hour_schedule(client["global_idx"], len(clients), active_percent,
                                              schedule_group, daywise_variation)
            if not any(active.values()):
                stats["uncovered"] += 1
                continue
            schedule = {"traffic_default": False, "weekdays_schedule": _get_schedule(active)}
        iface, radio, cfg = client["interface"], client["radio"], client["band_cfg"]
        fileop = build_fileop_sessions(iface, endpoints, cfg, schedule)
        clientop = build_clientop_sessions(iface, endpoints, cfg, schedule)
        all_fileop.extend(fileop)
        all_client.extend(clientop)
        for key, count in (("active_by_radio", 1), ("fileop_by_radio", len(fileop)),
                           ("clientop_by_radio", len(clientop))):
            stats[key][radio] = stats[key].get(radio, 0) + count
    return ({"status": "enable", "fileoperations": all_fileop} if all_fileop else None,
            {"status": "enable", "clientoperation": all_client} if all_client else None, stats)


def _fileop_breakdown_str(stats: dict, ap_bands: dict) -> str:
    """Render 'label=active×fileop_count=count, ...  (total=N)' per radio,
    same style as qwrap-traffic-config-dynamic-input.py's _breakdown_str."""
    fileop_by_radio = stats["fileop_by_radio"]
    parts = []
    for radio in sorted(fileop_by_radio):
        active   = stats["active_by_radio"].get(radio, 0)
        per_veth = ap_bands[radio]["fileop_count"]
        parts.append(f"{_RADIO_LABEL.get(radio, radio)}={active}x{per_veth}={fileop_by_radio[radio]}")
    total = sum(fileop_by_radio.values())
    return ", ".join(parts) + f"  (total={total})" if parts else "(total=0)"


def _client_breakdown_str(stats: dict, ap_bands: dict) -> str:
    parts = [f"{_RADIO_LABEL.get(r, r)}={stats['active_by_radio'].get(r, 0)}x"
             f"{ap_bands[r]['clientop_count']}={count}"
             for r, count in sorted(stats["clientop_by_radio"].items())]
    return ", ".join(parts) + f"  (total={sum(stats['clientop_by_radio'].values())})"


def configure_ap(ap_ip: str, clients: list[dict], endpoints: dict, ap_cfg: dict) -> dict:
    result         = {"ap": ap_ip}
    ap_bands       = ap_cfg["bands"]
    daywise_variation = ap_cfg["daywise_variation"]
    active_percent  = ap_cfg.get("active_percent", ACTIVE_PERCENT)
    schedule_group = ap_cfg.get("schedule_group", _default_schedule_group(ap_ip))

    fileop_payload, client_payload, stats = build_ap_payloads(
        clients, endpoints, ap_bands, active_percent, schedule_group, daywise_variation)

    band_summary = {
        _RADIO_LABEL[r]: f"{b['veth_count']}v/{b['fileop_count']}f/{b['clientop_count']}c/{b['ip_mode']}/{b['target_type']}"
        for r, b in ap_bands.items()
    }
    if daywise_variation == "off":
        log.info("[%s] %d clients — continuous traffic, scheduling off; active_percent ignored; bands=%s",
                 ap_ip, stats["total"], band_summary)
    else:
        rotation_desc = "rotating hourly only (same hours every day)" if not daywise_variation else "rotating hourly + varying by day-of-week"
        log.info("[%s] %d clients — ~%d active/hour (%s, active_percent=%g%%) bands=%s",
                 ap_ip, stats["total"], stats["active_count_per_hour"], rotation_desc, active_percent, band_summary)

    if stats["uncovered"] and active_percent > 0:
        log.warning(
            "[%s] %d/%d client(s) got ZERO active hours this run — active_percent=%g%% only allows "
            "%d active slot(s)/hour x %d hours, too few to rotate through all clients; "
            "increase active_percent or expand HOURS_BASE for full weekly coverage.",
            ap_ip, stats["uncovered"], stats["total"], active_percent,
            stats["active_count_per_hour"], len(HOURS_BASE),
        )

    log.info("[%s] daywise_variation = %s", ap_ip, daywise_variation)
    log.info("[%s] schedule_group = %d  # %s", ap_ip, schedule_group,
              "explicitly set in AP_CONFIG" if "schedule_group" in ap_cfg
              else "auto-derived from AP IP (no schedule_group set)")

    if fileop_payload:
        ok, msg = _api_post(ap_ip, "/device/traffic/fileop/config", fileop_payload)
        n = len(fileop_payload["fileoperations"])
        result["fileop"] = f"ok ({n} sessions)" if ok else f"FAIL: {msg}"
    else:
        result["fileop"] = "skipped – no generated sessions (existing config unchanged)"
    log.info("[%s] fileop  -> %s  [%s]", ap_ip, result["fileop"],
              _fileop_breakdown_str(stats, ap_bands))

    if client_payload:
        ok, msg = _api_post(ap_ip, "/device/traffic/client/config", client_payload)
        n = len(client_payload["clientoperation"])
        result["client"] = f"ok ({n} sessions)" if ok else f"FAIL: {msg}"
    else:
        result["client"] = "skipped – no generated sessions (existing config unchanged)"
    log.info("[%s] client  -> %s  [%s]", ap_ip, result["client"],
              _client_breakdown_str(stats, ap_bands))

    result["success"] = not any(str(result[key]).startswith("FAIL:") for key in ("fileop", "client"))
    return result


# --- Virtual-client list ------------------------------------------------------

_RADIO_LABEL = {0: "2.4G", 1: "5G", 2: "6G"}


def _clamp_band_cfg(radio: int, band_cfg: dict) -> dict:
    """Clamp veth_count to [0, MAX_VETH_PER_RADIO], warning if it was out of range."""
    cfg = dict(band_cfg)
    requested = cfg["veth_count"]
    cfg["veth_count"] = max(0, min(requested, MAX_VETH_PER_RADIO))
    if cfg["veth_count"] != requested:
        log.warning("%s veth_count %d clamped to %d (max %d)",
                    _RADIO_LABEL.get(radio, radio), requested, cfg["veth_count"], MAX_VETH_PER_RADIO)
    return cfg


def build_clients(ap_bands: dict[int, dict]) -> list[dict]:
    """Build the veth interface list for one AP from its resolved band config.
    ap_bands: {radio_int: {"veth_count", "fileop_count", "clientop_count", "ip_mode", "target_type"}}
    """
    clients: list[dict] = []
    global_idx = 0
    for radio, band_cfg in sorted(ap_bands.items()):
        for c in range(1, band_cfg["veth_count"] + 1):
            clients.append({
                "interface":  f"veth_in_{radio}_{c}",
                "radio":      radio,
                "global_idx": global_idx,
                "band_cfg":   band_cfg,
            })
            global_idx += 1
    return clients


# --- CLI ----------------------------------------------------------------------

_EXAMPLES = """examples:
  python3 qwrap-traffic-75-25.py --ap 10.87.169.175
  python3 qwrap-traffic-75-25.py --default
  python3 qwrap-traffic-75-25.py --default --ap 10.86.205.122,10.86.204.204
  python3 qwrap-traffic-75-25.py --default --dry-run --out payloads.json

Without --default: AP_CONFIG controls bands and per-AP active_percent;
ACTIVE_PERCENT and SEND_DAYWISE_VARIATION are granular-mode globals.
With --default: AP_IPS and DEFAULT_BAND_CFG control mass configuration.
ip_mode accepts only lowercase ipv4, ipv6 or dual in both modes.
Daywise variation (both modes): 0 = hourly rotation repeating daily;
1 = hourly rotation varying by weekday; "off" = no schedule, all clients
run continuously and active_percent is ignored.
Zero generated sessions skip that config request; existing AP traffic is not stopped.
--ap replaces the target list; mass mode accepts APs absent from inventories.
"""


class _HelpFormatter(argparse.RawDescriptionHelpFormatter):
    def __init__(self, prog):
        super().__init__(prog, max_help_position=40, width=200)


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="qwrap-traffic-75-25.py",
        usage=argparse.SUPPRESS,
        description="Configure reduced-load WifiAgent traffic on Qwrap APs",
        epilog=_EXAMPLES,
        formatter_class=_HelpFormatter,
    )
    p.add_argument("--default", action="store_true", help="Use DEFAULT_BAND_CFG with AP_IPS or --ap")
    p.add_argument("--ap", metavar="HOST[,HOST...]", default=None,
                   help="Comma-separated list of AP host/IPs to target instead of the selected mode inventory")
    p.add_argument("--dry-run", action="store_true",
                   help="Build payloads and write to --out without POSTing")
    p.add_argument("--out", default="traffic_payloads_claude.json", metavar="FILE")
    p.add_argument("--debug", action="store_true")
    return p.parse_args()


def resolveApList(args: argparse.Namespace) -> dict:
    """Resolve isolated per-AP configurations for the selected mode."""
    requested = list(dict.fromkeys(h.strip() for h in args.ap.split(",") if h.strip())) if args.ap is not None else None
    if requested == []:
        raise ValueError("--ap must contain at least one host/IP")
    if args.default:
        cfg = DEFAULT_BAND_CFG
        bands = {r: {"veth_count": cfg[key], **{k: cfg[k] for k in
                 ("fileop_count", "clientop_count", "ip_mode", "target_type")}}
                 for r, key in enumerate(("RADIO_2_4G_CLIENTS", "RADIO_5G_CLIENTS", "RADIO_6G_CLIENTS"))}
        return {ip: {"bands": {r: dict(b) for r, b in bands.items()},
                     "active_percent": cfg["active_percent"],
                     "daywise_variation": cfg["daywise_variation"]}
                for ip in (requested if requested is not None else AP_IPS)}
    missing = sorted(set(requested or []) - set(AP_CONFIG))
    if missing:
        raise ValueError(f"Host(s) not found in AP_CONFIG: {missing}")
    return {ip: {**AP_CONFIG[ip], "bands": {r: dict(b) for r, b in AP_CONFIG[ip]["bands"].items()},
                 "daywise_variation": SEND_DAYWISE_VARIATION}
            for ip in (requested if requested is not None else AP_CONFIG)}


def runConcurrently(func, apList: list[str], actionName: str) -> dict:
    '''Run func(ip) concurrently across apList (one worker per AP), same
    pattern as qwrap-manager.py's runConcurrently(). Exits the process if any
    AP fails.'''
    errors = []
    results = {}
    with ThreadPoolExecutor(max_workers=len(apList)) as executor:
        futureToHost = {executor.submit(func, ip): ip for ip in apList}
        for future in as_completed(futureToHost):
            host = futureToHost[future]
            try:
                results[host] = future.result()
                if isinstance(results[host], dict) and results[host].get("success") is False:
                    log.error('%s: %s FAILED: %s', host, actionName, results[host])
                    errors.append(host)
                else:
                    log.info(f'{host}: {actionName} succeeded')
            except Exception as e:
                log.error(f'{host}: {actionName} FAILED: {e}')
                errors.append(host)

    if errors:
        log.error(f'{actionName} failed on: {errors}')
        sys.exit(1)
    return results


# --- Main ---------------------------------------------------------------------

def main() -> None:
    args = _parse_args()
    if args.debug:
        log.setLevel(logging.DEBUG)

    print('-' * 40)
    print('Resolve target AP(s)')
    print('-' * 40)
    try:
        ap_config = resolveApList(args)
        for cfg in ap_config.values():
            if cfg["daywise_variation"] not in (0, 1, "off"):
                raise ValueError('daywise_variation must be 0, 1 or "off"')
            percent = cfg.get("active_percent", ACTIVE_PERCENT)
            if cfg["daywise_variation"] != "off" and (not isinstance(percent, (int, float)) or not 0 <= percent <= 100):
                raise ValueError("active_percent must be between 0 and 100")
            if cfg["daywise_variation"] != "off":
                if "schedule_group" in cfg and type(cfg["schedule_group"]) is not int:
                    raise ValueError("schedule_group must be an integer")
                if not HOURS_BASE or any(type(h) is not int or not 0 <= h <= 23 for h in HOURS_BASE) or len(set(HOURS_BASE)) != len(HOURS_BASE):
                    raise ValueError("HOURS_BASE must contain unique integer hours between 0 and 23")
            for radio, band in cfg["bands"].items():
                if type(radio) is not int or radio not in (0, 1, 2):
                    raise ValueError("radio must be 0, 1 or 2")
                for key in ("veth_count", "fileop_count", "clientop_count"):
                    if not isinstance(band[key], int) or band[key] < 0:
                        raise ValueError(f"{key} must be a nonnegative integer")
                band["ip_mode"] = _normalize_ip_mode(band["ip_mode"])
                if band["target_type"] not in ("hostname", "ip"):
                    raise ValueError("target_type must be hostname or ip")
    except ValueError as exc:
        log.error("Invalid configuration: %s", exc)
        sys.exit(1)

    print('\n' + '-' * 40)
    print('Build client payloads')
    print('-' * 40)
    ap_clients: dict[str, list[dict]] = {}
    for ip, cfg in ap_config.items():
        bands        = {r: _clamp_band_cfg(r, b) for r, b in cfg["bands"].items()}
        active_percent = cfg.get("active_percent", ACTIVE_PERCENT)
        daywise_variation = cfg["daywise_variation"]
        ap_config_entry = {"bands": bands, "active_percent": active_percent, "daywise_variation": daywise_variation}
        if "schedule_group" in cfg:
            ap_config_entry["schedule_group"] = cfg["schedule_group"]
        ap_config[ip] = ap_config_entry
        schedule_group = ap_config_entry.get("schedule_group", _default_schedule_group(ip))
        clients = build_clients(bands)
        if not clients:
            log.warning("[%s] all configured radios have veth_count=0 or no radios configured; skipping AP", ip)
            continue
        ap_clients[ip] = clients

        total        = len(clients)
        active_count = total if daywise_variation == "off" else _active_count_per_hour(total, active_percent)
        summary      = ", ".join(
            f"{_RADIO_LABEL.get(r, r)}={b['veth_count']}v/{b['fileop_count']}f/{b['clientop_count']}c/{b['ip_mode']}/{b['target_type']}"
            for r, b in sorted(bands.items())
        )
        schedule_desc = ("same active hours repeat every day (weekly recurring)" if not daywise_variation
                          else "active hours differ per day-of-week")
        if daywise_variation == "off":
            log.info("[%s] %d total clients — continuous traffic, scheduling off; active_percent ignored; bands=[%s]",
                     ip, total, summary)
        else:
            log.info("[%s] %d total clients — ~%d active/hour (active_percent=%g%%, rotating hourly "
                     "over %d-hour window; %s; schedule_group=%d)  bands=[%s]",
                     ip, total, active_count, active_percent, len(HOURS_BASE), schedule_desc, schedule_group, summary)
        if not _rotation_coverage_ok(total, active_percent, schedule_group, daywise_variation):
            log.warning(
                "[%s] active_percent=%g%% with %d clients only allows %d active slot(s)/hour x %d hours "
                "= %d active-slots per day — some client(s) will get ZERO active hours across the week. "
                "Increase active_percent or expand HOURS_BASE for full weekly coverage.",
                ip, active_percent, total, active_count, len(HOURS_BASE), active_count * len(HOURS_BASE),
            )

    if not ap_clients:
        log.error("Nothing to configure across all APs.")
        sys.exit(1)

    ap_url: dict[str, str] = {}
    for ip in ap_clients:
        url = _discovery_url_for(ip)
        if not url:
            log.error("No discovery URL for AP %s — add prefix to DISCOVERY_URLS", ip)
            sys.exit(1)
        ap_url[ip] = url

    endpoints_cache: dict[str, dict] = {}
    for url in sorted(set(ap_url.values())):
        endpoints_cache[url] = fetch_endpoints(url)

    ap_endpoints = {ip: endpoints_cache[ap_url[ip]] for ip in ap_clients}

    if args.dry_run:
        log.info("DRY-RUN: writing payloads to %s", args.out)
        bundle: dict[str, dict] = {}
        for ip in ap_clients:
            ap_cfg = ap_config[ip]
            ap_schedule_group = ap_cfg.get("schedule_group", _default_schedule_group(ip))
            fileop_payload, client_payload, stats = build_ap_payloads(
                ap_clients[ip], ap_endpoints[ip], ap_cfg["bands"], ap_cfg["active_percent"], ap_schedule_group, ap_cfg["daywise_variation"])
            bundle[ip] = {
                "ap_config":             ap_cfg,
                "fileop_url":            f"http://{ip}:{WIFIAGENT_PORT}/device/traffic/fileop/config",
                "client_url":            f"http://{ip}:{WIFIAGENT_PORT}/device/traffic/client/config",
                "fileop_payload":        fileop_payload,
                "client_payload":        client_payload,
                "active_count_per_hour": stats["active_count_per_hour"],
                "uncovered_clients":     stats["uncovered"],
                "fileop_session_count":  len(fileop_payload["fileoperations"]) if fileop_payload else 0,
                "client_session_count":  len(client_payload["clientoperation"]) if client_payload else 0,
            }
            log.info("  [%s] active/hour=%d uncovered=%d fileop=%d client=%d",
                     ip, bundle[ip]["active_count_per_hour"], bundle[ip]["uncovered_clients"],
                     bundle[ip]["fileop_session_count"], bundle[ip]["client_session_count"])
            log.info("  [%s] fileop breakdown [%s]", ip, _fileop_breakdown_str(stats, ap_cfg["bands"]))
            log.info("  [%s] client breakdown [%s]", ip, _client_breakdown_str(stats, ap_cfg["bands"]))
            if bundle[ip]["uncovered_clients"] and ap_cfg["active_percent"] > 0:
                log.warning("[%s] %d client(s) got ZERO active hours this run (active_percent=%g%% too low "
                            "for %d clients x %d hours)", ip, bundle[ip]["uncovered_clients"],
                            ap_cfg["active_percent"], len(ap_clients[ip]), len(HOURS_BASE))
        with open(args.out, "w") as fh:
            json.dump(bundle, fh, indent=2)
        log.info("Wrote %d AP payload(s) -> %s", len(bundle), args.out)
        return

    print('\n' + '-' * 40)
    print('Push config to AP(s) concurrently')
    print('-' * 40)
    log.info("Configuring %d APs ...", len(ap_clients))

    results = runConcurrently(
        lambda ip: configure_ap(ip, ap_clients[ip], ap_endpoints[ip], ap_config[ip]),
        list(ap_clients),
        "configure",
    )
    summary: list[dict] = list(results.values())

    W = 20
    numCols = 3
    ruleWidth = W * numCols + (numCols - 1) * 2
    print("\n" + "=" * ruleWidth)
    print(f"{'AP IP':<{W}}  {'FileOp':<{W}}  {'Client':<{W}}")
    print("=" * ruleWidth)
    for r in sorted(summary, key=lambda x: x["ap"]):
        print(f"{r['ap']:<{W}}  {r.get('fileop', '\u2014'):<{W}}  {r.get('client', '\u2014'):<{W}}")
    print("=" * ruleWidth + "\n")


if __name__ == "__main__":
    main()
