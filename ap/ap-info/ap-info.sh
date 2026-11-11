#!/bin/bash
# Print AP model, build, supplied IP, MAC and name using ~/bin/p to log in.
# Usage: ./ap-info.sh <IPv4> [--default]
# --default uses p's debug-build password login (p <IP> d).
# Overrides: AP_LOGIN_SCRIPT, AP_INFO_TIMEOUT (seconds, default 90).
set -euo pipefail

usage() { echo "Usage: $0 <IPv4> [--default]"; }
if [[ ${1:-} == -h || ${1:-} == --help ]]; then usage; exit 0; fi
if [[ $# -lt 1 || $# -gt 2 ]]; then usage >&2; exit 2; fi
ip=$1
if ! [[ $ip =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
    echo "Error: provide an IPv4 address." >&2; exit 2
fi
IFS=. read -r -a octets <<< "$ip"
for octet in "${octets[@]}"; do
    if (( 10#$octet > 255 )); then echo "Error: invalid IPv4 address." >&2; exit 2; fi
done
mode=${2:-}
if [[ -n $mode && $mode != --default ]]; then usage >&2; exit 2; fi
export AP_INFO_IP=$ip AP_INFO_MODE=$mode
export AP_LOGIN_SCRIPT=${AP_LOGIN_SCRIPT:-$HOME/bin/p}
export AP_INFO_TIMEOUT=${AP_INFO_TIMEOUT:-90}
if [[ ! -r $AP_LOGIN_SCRIPT ]]; then
    echo "Error: cannot read login script: $AP_LOGIN_SCRIPT" >&2; exit 1
fi
if ! command -v expect >/dev/null 2>&1; then
    echo "Error: expect is required (the same dependency as ~/bin/p)." >&2; exit 1
fi
if ! [[ $AP_INFO_TIMEOUT =~ ^[1-9][0-9]*$ ]]; then
    echo "Error: AP_INFO_TIMEOUT must be a positive integer." >&2; exit 2
fi

# Hide the login transcript: p prints the challenge response. Only capture
# the output bracketed by our markers, after a root-shell prompt appears.
output=$(expect <<'EXPECT'
log_user 0
set timeout $env(AP_INFO_TIMEOUT)
match_max 65536
set args [list bash $env(AP_LOGIN_SCRIPT) $env(AP_INFO_IP)]
if {$env(AP_INFO_MODE) eq "--default"} { lappend args d }
spawn -noecho {*}$args
expect {
    -re {(?m)^[^\r\n]*#[ \t]*$} {}
    timeout { puts stderr "Error: timed out waiting for the AP root shell via p."; exit 1 }
    eof { puts stderr "Error: p exited before reaching the AP root shell."; exit 1 }
}
# Keep this command on one line for the remote interactive shell. Matching
# whole marker lines prevents the echoed command from becoming report data.
send -- {printf '\n__AP_INFO_BEGIN__\n'; cli -c "show device info"; ap_info_rc=$?; grep -i device_name /opt/sensor/sensor.conf; printf '\n__AP_INFO_END__:%s\n' "$ap_info_rc"}
send -- "\r"
expect {
    -re {\r?\n__AP_INFO_BEGIN__\r?\n} {}
    timeout { puts stderr "Error: AP command did not start."; exit 1 }
    eof { puts stderr "Error: AP disconnected before collecting data."; exit 1 }
}
expect {
    -re {\r?\n__AP_INFO_END__:([0-9]+)\r?\n} {
        set report $expect_out(buffer)
        set status $expect_out(1,string)
        set end [string first "__AP_INFO_END__:" $report]
        puts -nonewline [string range $report 0 [expr {$end - 1}]]
        send -- "exit\r"
        if {$status != 0} {
            puts stderr "Error: cli -c \"show device info\" failed (status $status)."
            exit 1
        }
    }
    timeout { puts stderr "Error: timed out collecting AP information."; exit 1 }
    eof { puts stderr "Error: AP disconnected while collecting data."; exit 1 }
}
EXPECT
)

printf '%s\n' "$output" | tr -d '\r' | awk -v ip="$ip" '
    /^Device model:[[:space:]]*/ {
        model=$0; sub(/^[^:]*:[[:space:]]*/, "", model)
    }
    /^Device build:[[:space:]]*/ {
        build=$0; sub(/^[^:]*:[[:space:]]*/, "", build)
    }
    /^Device MAC address:[[:space:]]*/ {
        mac=$0; sub(/^[^:]*:[[:space:]]*/, "", mac)
    }
    /^[[:space:]]*[Dd][Ee][Vv][Ii][Cc][Ee]_[Nn][Aa][Mm][Ee][[:space:]]*=/ {
        name=$0; sub(/^[^=]*=[[:space:]]*/, "", name)
        sub(/[[:space:]]*$/, "", name)
        if (name ~ /^".*"$/ || name ~ /^\047.*\047$/) name=substr(name, 2, length(name)-2)
    }
    END {
        printf "%-8s : %s\n", "AP Model", model
        printf "%-8s : %s\n", "AP Build", build
        printf "%-8s : %s\n", "AP IP", ip
        printf "%-8s : %s\n", "AP MAC", mac
        printf "%-8s : %s\n", "AP Name", name
        if (model == "" || build == "" || mac == "" || name == "") {
            print "Error: one or more AP fields are missing; check the AP command output/configuration." > "/dev/stderr"
            exit 1
        }
    }
'
