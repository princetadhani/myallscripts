"""

py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action configure --ap 10.87.169.175,10.87.169.130,10.87.169.87,10.87.169.17,10.87.169.113,10.87.169.112,10.87.169.243
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action configure --config-persist enable --ap 10.87.169.175,10.87.169.130,10.87.169.87,10.87.169.17,10.87.169.113,10.87.169.112,10.87.169.243 
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action deconfigure --ap 10.87.169.175,10.87.169.130,10.87.169.87,10.87.169.17,10.87.169.113,10.87.169.112,10.87.169.243 
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action config-persist-enable --ap 10.87.169.175,10.87.169.130,10.87.169.87,10.87.169.17,10.87.169.113,10.87.169.112,10.87.169.243 
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action save-qwrap-config-yaml --ap 10.87.169.175,10.87.169.130,10.87.169.87,10.87.169.17,10.87.169.113,10.87.169.112,10.87.169.243 
py /Users/prince.tadhani/myallscripts/qwrap/qwrap-configuration-script/qwrap-manager.py --action apply-qwrap-config-yaml --ap 10.87.169.175,10.87.169.130,10.87.169.87,10.87.169.17,10.87.169.113,10.87.169.112,10.87.169.243 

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
DEFAULT_CLI_USERNAME = "root"
DEFAULT_CLI_PASSWORD = "arastra"


#########################################################################################################################################
#                                             Define the AP's here which need to configure                                              #
#########################################################################################################################################
AP_LIST = [ 

    {
        "host": "10.87.169.175",
        "mloEnabled": 1,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S3-3-1x-peap-dynamic-vlan",
                "security":         "wpa3-dot1x",
                "eapType":          "peap",
                "username":         "Role-VLan3605-RA",
                "password":         "Role-VLan3605-RA",
                "keyMgmt":          "FT-EAP",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            1: {  # 5ghz
                "ssid":             "S3-3-1x-peap-dynamic-vlan",
                "security":         "wpa3-dot1x",
                "eapType":          "peap",
                "username":         "Role-VLan3605-RA",
                "password":         "Role-VLan3605-RA",
                "keyMgmt":          "FT-EAP",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            2: {  # 6ghz
                "ssid":             "S3-3-1x-peap-dynamic-vlan",
                "security":         "wpa3-dot1x",
                "eapType":          "peap",
                "username":         "Role-VLan3605-RA",
                "password":         "Role-VLan3605-RA",
                "keyMgmt":          "FT-EAP",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
        },
    },

   
    {
        "host": "10.87.169.130",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S3-2-1x-agni-VxLAN",
                "security":         "wpa2-dot1x",
                "eapType":          "tls",
                "digitalCertPath":  "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/vxlan-vni-932@qwrap.com/vxlan-vni-932@qwrap.com-client.pem",
                "privateKeyPath":   "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/vxlan-vni-932@qwrap.com/vxlan-vni-932@qwrap.com-key.pem",
                "serverCaCertPath": "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/vxlan-vni-932@qwrap.com/vxlan-vni-932@qwrap.com-ca.pem",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            1: {  # 5ghz
                "ssid":             "S3-2-1x-agni-VxLAN",
                "security":         "wpa2-dot1x",
                "eapType":          "tls",
                "digitalCertPath":  "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/vxlan-vni-932@qwrap.com/vxlan-vni-932@qwrap.com-client.pem",
                "privateKeyPath":   "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/vxlan-vni-932@qwrap.com/vxlan-vni-932@qwrap.com-key.pem",
                "serverCaCertPath": "/Users/prince.tadhani/myallscripts/qwrap/qwrap-certs/vxlan-vni-932@qwrap.com/vxlan-vni-932@qwrap.com-ca.pem",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            2: {  # 6ghz
                "ssid":             "S3-3-1x-peap-dynamic-vlan",
                "security":         "wpa3-dot1x",
                "eapType":          "peap",
                "username":         "S3-3-1x-peap-dynamic-vlan-Vlan-3606",
                "password":         "S3-3-1x-peap-dynamic-vlan-Vlan-3606",
                "keyMgmt":          "FT-EAP",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
        },
    },

    {
        "host": "10.87.169.87",
        "mloEnabled": 1,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S3-3-sae-ssid-scheduling",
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
                "ssid":             "S3-3-sae-ssid-scheduling",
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
                "ssid":             "S3-3-sae-ssid-scheduling",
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


    {
        "host": "10.87.169.17",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S3-2-psk-pub-GUA-VlanPool",
                "security":         "wpa2",
                "passphrase":       "Hello@123",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            1: {  # 5ghz
                "ssid":             "S3-2-psk-pub-GUA-VlanPool",
                "security":         "wpa2",
                "passphrase":       "Hello@123",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            2: {  # 6ghz
                "ssid":             "S3-3-sae-ssid-scheduling",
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


    {
        "host": "10.87.169.113",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S3-OWE-internal-portal",
                "security":         "owe",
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
                "ssid":             "S3-OWE-internal-portal",
                "security":         "owe",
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
                "ssid":             "S3-OWE-internal-portal",
                "security":         "owe",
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

    {
        "host": "10.87.169.112",
        "mloEnabled": 0,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S3-OWE-internal-portal",
                "security":         "owe",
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
                "ssid":             "S3-OWE-internal-portal",
                "security":         "owe",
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
                "ssid":             "S3-OWE-internal-portal",
                "security":         "owe",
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


    {
        "host": "10.87.169.243",
        "mloEnabled": 1,
        "radios": {
            0: {  # 2.4ghz
                "ssid":             "S3-3-1x-peap-dynamic-vlan",
                "security":         "wpa3-dot1x",
                "eapType":          "peap",
                "username":         "S3-3-1x-peap-dynamic-vlan-Vlan-3603",
                "password":         "S3-3-1x-peap-dynamic-vlan-Vlan-3603",
                "keyMgmt":          "FT-EAP",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            1: {  # 5ghz
                "ssid":             "S3-3-1x-peap-dynamic-vlan",
                "security":         "wpa3-dot1x",
                "eapType":          "peap",
                "username":         "S3-3-1x-peap-dynamic-vlan-Vlan-3603",
                "password":         "S3-3-1x-peap-dynamic-vlan-Vlan-3603",
                "keyMgmt":          "FT-EAP",
                "clients": {
                    "count":          28,
                    "hostnamePrefix": "",
                    "ipv4":           0,
                    "ipv6":           1,
                },
            },
            2: {  # 6ghz
                "ssid":             "S3-3-1x-peap-dynamic-vlan",
                "security":         "wpa3-dot1x",
                "eapType":          "peap",
                "username":         "S3-3-1x-peap-dynamic-vlan-Vlan-3603",
                "password":         "S3-3-1x-peap-dynamic-vlan-Vlan-3603",
                "keyMgmt":          "FT-EAP",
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
