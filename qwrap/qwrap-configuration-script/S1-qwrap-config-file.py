"""

py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action configure --ap 10.86.205.122,10.86.204.204,10.86.205.60,10.86.205.223,10.86.204.227,10.86.205.165
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action configure --config-persist enable --ap 10.86.205.122,10.86.204.204,10.86.205.60,10.86.205.223,10.86.204.227,10.86.205.165
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action deconfigure --ap 10.86.205.122,10.86.204.204,10.86.205.60,10.86.205.223,10.86.204.227,10.86.205.165
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action config-persist-enable --ap 10.86.205.122,10.86.204.204,10.86.205.60,10.86.205.223,10.86.204.227,10.86.205.165
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action save-qwrap-config-yaml --ap 10.86.205.122,10.86.204.204,10.86.205.60,10.86.205.223,10.86.204.227,10.86.205.165
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action apply-qwrap-config-yaml --ap 10.86.205.122,10.86.204.204,10.86.205.60,10.86.205.223,10.86.204.227,10.86.205.165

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
        "host": "10.86.205.122",
        "mloEnabled": 0, #1
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S1-Agni-Corp",
                "security":         "wpa3-dot1x",
                "eapType":          "tls",
                "digitalCertPath":  "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP3003@qwrap.com/qwrapAP3003@qwrap.com-client.pem",
                "privateKeyPath":   "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP3003@qwrap.com/qwrapAP3003@qwrap.com-key.pem",
                "serverCaCertPath": "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP3003@qwrap.com/qwrapAP3003@qwrap.com-ca.pem",
                "keyMgmt":          "FT-EAP",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            1: {  # 5ghz
                "ssid":             "S1-Agni-Corp",
                "security":         "wpa3-dot1x",
                "eapType":          "tls",
                "digitalCertPath":  "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP3003@qwrap.com/qwrapAP3003@qwrap.com-client.pem",
                "privateKeyPath":   "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP3003@qwrap.com/qwrapAP3003@qwrap.com-key.pem",
                "serverCaCertPath": "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP3003@qwrap.com/qwrapAP3003@qwrap.com-ca.pem",
                "keyMgmt":          "FT-EAP",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            2: {  # 6ghz
                "ssid":             "S1-Agni-Corp",
                "security":         "wpa3-dot1x",
                "eapType":          "tls",
                "digitalCertPath":  "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP3003@qwrap.com/qwrapAP3003@qwrap.com-client.pem",
                "privateKeyPath":   "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP3003@qwrap.com/qwrapAP3003@qwrap.com-key.pem",
                "serverCaCertPath": "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP3003@qwrap.com/qwrapAP3003@qwrap.com-ca.pem",
                "keyMgmt":          "FT-EAP",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
        },
    },

############################################################################################################################


    {
        "host": "10.86.204.204",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S1-GPSK",
                "security":         "wpa2",
                "passphrase":       "welcome3005",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            1: {  # 5ghz
                "ssid":             "S1-GPSK",
                "security":         "wpa2",
                "passphrase":       "welcome3006",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            2: {  # 6ghz
                "ssid":             "S1-Agni-Corp",
                "security":         "wpa3-dot1x",
                "eapType":          "tls",
                "digitalCertPath":  "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP3004@qwrap.com/qwrapAP3004@qwrap.com-client.pem",
                "privateKeyPath":   "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP3004@qwrap.com/qwrapAP3004@qwrap.com-key.pem",
                "serverCaCertPath": "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/qwrapAP3004@qwrap.com/qwrapAP3004@qwrap.com-ca.pem",
                "keyMgmt":          "FT-EAP",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
        },
    },

############################################################################################################################


    {
        "host": "10.86.205.60",
        "mloEnabled": 0, #1
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S1-Vxlan-OWE",
                "security":         "owe",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            1: {  # 5ghz
                "ssid":             "S1-Vxlan-OWE",
                "security":         "owe",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            2: {  # 6ghz
                "ssid":             "S1-Vxlan-OWE",
                "security":         "owe",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
        },
    },

############################################################################################################################


    {
        "host": "10.86.204.227",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S1-EoGRE",
                "security":         "wpa2-dot1x",
                "eapType":          "peap",
                "username":         "eogre",
                "password":         "eogre",
                "keyMgmt":          "FT-EAP",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            1: {  # 5ghz
                "ssid":             "S1-EoGRE",
                "security":         "wpa2-dot1x",
                "eapType":          "peap",
                "username":         "S1-EoGRE-Dynamic-Vlan-3013",
                "password":         "S1-EoGRE-Dynamic-Vlan-3013",
                "keyMgmt":          "FT-EAP",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            2: {  # 6ghz
                "ssid":             "S1-APHP-WPA3-SAE",
                "security":         "wpa3",
                "passphrase":       "Hello@123",
                "portal": {                     # Optional; remove this dictionary when no portal is used
                    "portalType": "internal",   # internal or external
                    "action": "auth",           # auth or logoff during --action configure
                },
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
        },
    },

############################################################################################################################


    {
        "host": "10.86.205.165",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S1-NAT-PSK",
                "security":         "wpa2",
                "passphrase":       "Hello@123",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            1: {  # 5ghz
                "ssid":             "S1-NAT-PSK",
                "security":         "wpa2",
                "passphrase":       "Hello@123",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            2: {  # 6ghz
                "ssid":             "S1-APHP-WPA3-SAE",
                "security":         "wpa3",
                "passphrase":       "Hello@123",
                "portal": {                     # Optional; remove this dictionary when no portal is used
                    "portalType": "internal",   # internal or external
                    "action": "auth",           # auth or logoff during --action configure
                },
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
        },
    },

############################################################################################################################

    {
        "host": "10.86.205.90",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S1-APHP-WPA3-SAE",
                "security":         "wpa3",
                "passphrase":       "Hello@123",
                "portal": {                     # Optional; remove this dictionary when no portal is used
                    "portalType": "internal",   # internal or external
                    "action": "auth",           # auth or logoff during --action configure
                },
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            1: {  # 5ghz
                "ssid":             "S1-APHP-WPA3-SAE",
                "security":         "wpa3",
                "passphrase":       "Hello@123",
                "portal": {                     # Optional; remove this dictionary when no portal is used
                    "portalType": "internal",   # internal or external
                    "action": "auth",           # auth or logoff during --action configure
                },
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            2: {  # 6ghz
                "ssid":             "S1-APHP-WPA3-SAE",
                "security":         "wpa3",
                "passphrase":       "Hello@123",
                "portal": {                     # Optional; remove this dictionary when no portal is used
                    "portalType": "internal",   # internal or external
                    "action": "auth",           # auth or logoff during --action configure
                },
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
        },
    },

############################################################################################################################


    {
        "host": "10.86.205.88",
        "mloEnabled": 0, #1
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S1-Vxlan-VlanPool",
                "security":         "wpa3-dot1x",
                "eapType":          "peap",
                "username":         "vxlanvlanpool",
                "password":         "vxlanvlanpool",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            1: {  # 5ghz
                "ssid":             "S1-Vxlan-VlanPool",
                "security":         "wpa3-dot1x",
                "eapType":          "peap",
                "username":         "vxlanvlanpool",
                "password":         "vxlanvlanpool",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
            2: {  # 6ghz
                "ssid":             "S1-Vxlan-VlanPool",
                "security":         "wpa3-dot1x",
                "eapType":          "peap",
                "username":         "vxlanvlanpool",
                "password":         "vxlanvlanpool",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           1,
                    "ipv6":           0,
                },
            },
        },
    },
    
]
