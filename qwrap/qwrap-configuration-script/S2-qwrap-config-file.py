"""

py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action configure --ap 10.86.205.82,10.86.205.240,10.86.205.157,10.86.205.90,10.86.205.88,10.86.205.49
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action configure --config-persist enable --ap 10.86.205.82,10.86.205.240,10.86.205.157,10.86.205.90,10.86.205.88,10.86.205.49
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action deconfigure --ap 10.86.205.82,10.86.205.240,10.86.205.157,10.86.205.90,10.86.205.88,10.86.205.49
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action config-persist-enable --ap 10.86.205.82,10.86.205.240,10.86.205.157,10.86.205.90,10.86.205.88,10.86.205.49
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action save-qwrap-config-yaml --ap 10.86.205.82,10.86.205.240,10.86.205.157,10.86.205.90,10.86.205.88,10.86.205.49
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action apply-qwrap-config-yaml --ap 10.86.205.82,10.86.205.240,10.86.205.157,10.86.205.90,10.86.205.88,10.86.205.49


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

#########################################################################################################################################
#                                             Define the AP's here which need to configure                                              #
#########################################################################################################################################
AP_LIST = [

    {
        "host": "10.86.205.82",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S2-Agni-Office-192Bit",
                "security":         "wpa3-dot1x",
                "eapType":          "tls",
                "digitalCertPath":  "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP-IPv6-3079@qwrap.com/qwrapAP-IPv6-3079@qwrap.com-client.pem",
                "privateKeyPath":   "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP-IPv6-3079@qwrap.com/qwrapAP-IPv6-3079@qwrap.com-key.pem",
                "serverCaCertPath": "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP-IPv6-3079@qwrap.com/qwrapAP-IPv6-3079@qwrap.com-ca.pem",
                "keyMgmt":          "FT-EAP-SHA384",
                "groupCipher":      "GCMP-256",
                "pairwiseCipher":   "GCMP-256",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            1: {  # 5ghz
                "ssid":             "S2-Agni-Office-192Bit",
                "security":         "wpa3-dot1x",
                "eapType":          "tls",
                "digitalCertPath":  "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP-IPv6-3079@qwrap.com/qwrapAP-IPv6-3079@qwrap.com-client.pem",
                "privateKeyPath":   "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP-IPv6-3079@qwrap.com/qwrapAP-IPv6-3079@qwrap.com-key.pem",
                "serverCaCertPath": "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP-IPv6-3079@qwrap.com/qwrapAP-IPv6-3079@qwrap.com-ca.pem",
                "keyMgmt":          "FT-EAP-SHA384",
                "groupCipher":      "GCMP-256",
                "pairwiseCipher":   "GCMP-256",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            2: {  # 6ghz
                "ssid":             "S2-Agni-Office-192Bit",
                "security":         "wpa3-dot1x",
                "eapType":          "tls",
                "digitalCertPath":  "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP-IPv6-3080@qwrap.com/qwrapAP-IPv6-3080@qwrap.com-client.pem",
                "privateKeyPath":   "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP-IPv6-3080@qwrap.com/qwrapAP-IPv6-3080@qwrap.com-key.pem",
                "serverCaCertPath": "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP-IPv6-3080@qwrap.com/qwrapAP-IPv6-3080@qwrap.com-ca.pem",
                "keyMgmt":          "FT-EAP-SHA384",
                "groupCipher":      "GCMP-256",
                "pairwiseCipher":   "GCMP-256",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
        },
    },


    ################################################################################

    {
        "host": "10.86.205.240",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S2-Dynamic-Vlan",
                "security":         "wpa2-dot1x",
                "eapType":          "peap",
                "username":         "S2-Dynamic-Vlan-ssid-vlan",
                "password":         "S2-Dynamic-Vlan-ssid-vlan",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            1: {  # 5ghz
                "ssid":             "S2-Dynamic-Vlan",
                "security":         "wpa3-dot1x",
                "eapType":          "peap",
                "username":         "S2-Dynamic-Vlan-role",
                "password":         "S2-Dynamic-Vlan-role",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            2: {  # 6ghz
                "ssid":             "S2-Dynamic-Vlan",
                "security":         "wpa3-dot1x",
                "eapType":          "peap",
                "username":         "S2-Dynamic-Vlan-3082",
                "password":         "S2-Dynamic-Vlan-3082",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
        },
    },
#####################################################################################


    {
        "host": "10.86.205.157",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S2-VlanPool",
                "security":         "wpa3",
                "passphrase":       "Hello@123",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            1: {  # 5ghz
                "ssid":             "S2-VlanPool",
                "security":         "wpa3",
                "passphrase":       "Hello@123",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            2: {  # 6ghz
                "ssid":             "S2-VlanPool",
                "security":         "wpa3",
                "passphrase":       "Hello@123",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
        },
    },
###################################################################################

    {
        "host": "10.86.205.90",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S2-APHP-WPA3-T-SAE",
                "security":         "wpa2",
                "passphrase":       "Hello@123",
                "portal": {                     # Optional; remove this dictionary when no portal is used
                    "portalType": "internal",   # internal or external
                    "action": "auth",           # auth or logoff during --action configure
                },
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            1: {  # 5ghz
                "ssid":             "S2-APHP-WPA3-T-SAE",
                "security":         "wpa3",
                "passphrase":       "Hello@123",
                "portal": {                     # Optional; remove this dictionary when no portal is used
                    "portalType": "internal",   # internal or external
                    "action": "auth",           # auth or logoff during --action configure
                },
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            2: {  # 6ghz
                "ssid":             "S2-APHP-WPA3-T-SAE",
                "security":         "wpa3",
                "passphrase":       "Hello@123",
                "portal": {                     # Optional; remove this dictionary when no portal is used
                    "portalType": "internal",   # internal or external
                    "action": "auth",           # auth or logoff during --action configure
                },
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
        },
    },


###################################################################################

    {
        "host": "10.86.205.88",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S2-OWE-Firewall",
                "security":         "owe",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            1: {  # 5ghz
                "ssid":             "S2-OWE-Firewall",
                "security":         "owe",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            2: {  # 6ghz
                "ssid":             "S2-OWE-Firewall",
                "security":         "owe",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
        },
    },

####################################################################################

    {
        "host": "10.86.205.49",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S2-GPSK",
                "security":         "wpa2",
                "passphrase":       "welcome3080ra",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            1: {  # 5ghz
                "ssid":             "S2-GPSK",
                "security":         "wpa2",
                "passphrase":       "welcome3081dhcpv6",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            2: {  # 6ghz S2-OWE-Firewall
                "ssid":             "S2-OWE-Firewall",
                "security":         "owe",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                }, 
            },
        },
    },








   
]
