"""
QWRAP AP configuration file.

Edit AP_LIST below. Each entry is one standalone QWRAP AP with up to 3 radios
(0=2.4ghz, 1=5ghz, 2=6ghz). For a radio you don't want to touch, leave its
dict as {} (skipped for configure/deconfigure).

All possible per-radio fields are listed below (leave unused ones as None):

    ssid              - SSID name                                                   
    security          - "open" | "owe" | "wpa2" | "wpa2-dot1x" | "wpa3" | "wpa3-dot1x" | "wpa3-dot1x-192"
    passphrase        - PSK/SAE passphrase                                              (wpa2 / wpa3)
    eapType           - "peap" | "tls"                                                  (wpa2-dot1x / wpa3-dot1x)
    username          - dot1x username                                                  (peap: required)   
                                                                                        (tls: optional - auto-derived from digitalCertPath's CN if omitted, same as CueQwrapCluster)                   
    password          - dot1x password                                                  (peap only)
    digitalCertPath   - client cert .pem LOCAL path on this laptop                      (tls only)
    privateKeyPath    - private key .pem LOCAL path on this laptop                      (tls only)
    privateKeyPassword - Optional private key password (tls only; default: "", flag omitted when empty)
    serverCaCertPath  - CA cert .pem LOCAL path on this laptop                          (tls only)
    keyMgmt           - "WPA-EAP" | "WPA-EAP-SHA256" | "FT-EAP" | "WPA-EAP-SUITE-B-192"
    bssid             - Specific BSSID to connect to
    ieee80211w        - "disabled" | "optional" | "required" (sent as CLI 0/1/2)
    groupCipher       - "GCMP-256" | "CCMP"
    pairwiseCipher    - "GCMP-256" | "CCMP"
    protocol          - "N" | "VHT" | "HE" | "EHT"
    channelWidth      - 20 | 40 | 80 | 160 | 320
    
    portal            - Optional dictionary for qwrap portal (unsupported with MLO):
                             portalType      - internal or external
                             portalSecretKey - External portal RADIUS secret (empty: omitted)
                             portalUsername  - External portal username (empty: use SSID username)
                             portalPassword  - External portal password (empty: use SSID password)
                             action          - auth (default) or logoff for the configure workflow
                             clientIds       - "1,4-8,28", or ""/omit to discover all actual IDs
                             version         - 4 or 6, or ""/omit to derive from clients.ipv4/ipv6
                         CLI --client-ids/--version override portal values; portal values override defaults.
                         If both IP families are enabled, run one command for each version.
                         Remove portal entirely for radios without a portal.
                         configure: radios -> clients -> portal settings -> auth/logoff.
                         portal-configure: settings only; portal-auth/portal-logoff: client action only.


    clients           - Optional dictonary to add virtual clients to this radio after it's configured (mirrors qwraptor's Client Configuration panel):
                             count          - Number of virtual clients to add (1-28)
                             hostnamePrefix - Hostname prefix for the clients (default: None, uses device name)
                             ipv4           - 1 to have clients acquire an IPv4 address via DHCP (default: 0)
                             ipv6           - 1 to have clients acquire an IPv6 address (default: 0)
                         To add clients to a radio: define the "clients" dict with a count (1-28) i.e "count":          28.
                         To NOT add clients to a radio: either don't define the "clients" dict at all, or define it with count: 0.

AP-level mloEnabled: 0 = disabled (default), 1 = enabled for Wi-Fi 7 MLO.
Populate radios 0, 1 and 2 with identical settings for three-band MLO.
MLO supports only wpa3, wpa3-dot1x and owe. Every nonempty radio dict must
be identical, including clients: count is a shared total, added/removed once.
Use None/omit protocol and channelWidth for per-band maximum defaults, or
choose values supported by every linked band. MLO IPv6 (clients.ipv6: 1)
requires AP build 23.2.0F-12 or later; older/unrecognized builds are rejected.
Client association control is unsupported in MLO mode. Changing mode deconfigures existing
radios of the other mode, implicitly removing their clients (including radios
left empty in this file). Unsupported APs fail before mode reconfiguration.
For groupCipher/pairwiseCipher, None/omission uses the device default
(Qwraptor's combined GCMP-256+CCMP selection); do not send that combined label.

NOTE: keyMgmt "WPA-EAP-SUITE-B-192" generally requires groupCipher/pairwiseCipher
      "GCMP-256" and disables FT roaming (FT-EAP not settable together with it).

NOTE: For eapType "tls", digitalCertPath/privateKeyPath/serverCaCertPath must be
      LOCAL paths on this laptop. qwrap-manager.py automatically SCPs each file
      to "/root/<username>/<filename>" on the AP (creating the directory if
      needed) and rewrites the CLI command to use the AP-side path, mirroring
      CueQwrapCluster's cert upload behavior. No manual SCP or AP-side path is
      needed. If "username" is left blank, it's auto-extracted from
      digitalCertPath's certificate commonName (CN) - you can remove that field
      entirely for eapType "tls".
"""

# Global CLI credentials used for every AP (only add "cliUsername"/"cliPassword"
# keys to a specific AP dict below if that one AP needs different credentials).
DEFAULT_CLI_USERNAME = "root"
DEFAULT_CLI_PASSWORD = "arastra"


# TEMPLATE - copy this block per AP, paste into AP_LIST below, fill in the host
# IP and only the fields you need per radio - remove any field you don't need.
# Leave a radio as {} (or remove its line) to skip it entirely - it will NOT be
# configured/deconfigured.
#
# Fields pre-filled with "opt1 | opt2 | ..." are pick-one enums - replace the
# whole string with just the option you want (e.g. "security": "wpa3"). Fields
# left as "" (ssid, passphrase, username, password, bssid, cert paths) are
# free-text - fill in your own value.
"""

    {
        "host": "",
        "mloEnabled": 0,  # 1: linked radios share identical settings and clients
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "",
                "security":         "open | owe | wpa2 | wpa2-dot1x | wpa3 | wpa3-dot1x | wpa3-dot1x-192",
                "passphrase":       "",
                "eapType":          "peap | tls",
                "username":         "",
                "password":         "",
                "digitalCertPath":  "",
                "privateKeyPath":   "",
                "privateKeyPassword": "",  # Optional; EAP-TLS only
                "serverCaCertPath": "",
                "keyMgmt":          "WPA-EAP | WPA-EAP-SHA256 | FT-EAP | WPA-EAP-SUITE-B-192",
                "bssid":            "",
                "ieee80211w":       "disabled | optional | required",
                "groupCipher":      "GCMP-256 | CCMP",
                "pairwiseCipher":   "GCMP-256 | CCMP",
                "portal": {  # Optional; remove this dictionary when no portal is used
                    "portalType": "internal",  # internal or external
                    "portalSecretKey": "",  # External portal with RADIUS authentication
                    "portalUsername": "",   # Empty: use SSID username
                    "portalPassword": "",   # Empty: use SSID password
                    "action": "auth",       # auth or logoff during --action configure
                    "clientIds": "",        # Empty: discover actual IDs from the AP
                    "version": "",          # Empty: derive from clients.ipv4/ipv6 (both = two commands)
                },
                "protocol":         "N | VHT | HE | EHT",
                "channelWidth":     "20 | 40 | 80 | 160 | 320",
                "clients": {
                    "count":          0,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           0,
                },
            },
            1: {  # 5ghz
                "ssid":             "",
                "security":         "open | owe | wpa2 | wpa2-dot1x | wpa3 | wpa3-dot1x | wpa3-dot1x-192",
                "passphrase":       "",
                "eapType":          "peap | tls",
                "username":         "",
                "password":         "",
                "digitalCertPath":  "",
                "privateKeyPath":   "",
                "privateKeyPassword": "",  # Optional; EAP-TLS only
                "serverCaCertPath": "",
                "keyMgmt":          "WPA-EAP | WPA-EAP-SHA256 | FT-EAP | WPA-EAP-SUITE-B-192",
                "bssid":            "",
                "ieee80211w":       "disabled | optional | required",
                "groupCipher":      "GCMP-256 | CCMP",
                "pairwiseCipher":   "GCMP-256 | CCMP",
                "portal": {  # Optional; remove this dictionary when no portal is used
                    "portalType": "internal",  # internal or external
                    "portalSecretKey": "",  # External portal with RADIUS authentication
                    "portalUsername": "",   # Empty: use SSID username
                    "portalPassword": "",   # Empty: use SSID password
                    "action": "auth",       # auth or logoff during --action configure
                    "clientIds": "",        # Empty: discover actual IDs from the AP
                    "version": "",          # Empty: derive from clients.ipv4/ipv6 (both = two commands)
                },
                "protocol":         "N | VHT | HE | EHT",
                "channelWidth":     "20 | 40 | 80 | 160 | 320",
                "clients": {
                    "count":          0,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           0,
                },
            },
            2: {  # 6ghz
                "ssid":             "",
                "security":         "open | owe | wpa2 | wpa2-dot1x | wpa3 | wpa3-dot1x | wpa3-dot1x-192",
                "passphrase":       "",
                "eapType":          "peap | tls",
                "username":         "",
                "password":         "",
                "digitalCertPath":  "",
                "privateKeyPath":   "",
                "privateKeyPassword": "",  # Optional; EAP-TLS only
                "serverCaCertPath": "",
                "keyMgmt":          "WPA-EAP | WPA-EAP-SHA256 | FT-EAP | WPA-EAP-SUITE-B-192",
                "bssid":            "",
                "ieee80211w":       "disabled | optional | required",
                "groupCipher":      "GCMP-256 | CCMP",
                "pairwiseCipher":   "GCMP-256 | CCMP",
                "portal": {  # Optional; remove this dictionary when no portal is used
                    "portalType": "internal",  # internal or external
                    "portalSecretKey": "",  # External portal with RADIUS authentication
                    "portalUsername": "",   # Empty: use SSID username
                    "portalPassword": "",   # Empty: use SSID password
                    "action": "auth",       # auth or logoff during --action configure
                    "clientIds": "",        # Empty: discover actual IDs from the AP
                    "version": "",          # Empty: derive from clients.ipv4/ipv6 (both = two commands)
                },
                "protocol":         "N | VHT | HE | EHT",
                "channelWidth":     "20 | 40 | 80 | 160 | 320",
                "clients": {
                    "count":          0,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           0,
                },
            },
        },
    },

"""
#########################################################################################################################################
#                                             Define the AP's here which need to configure                                              #
#########################################################################################################################################
AP_LIST = [
    
]
