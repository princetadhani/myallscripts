#!/bin/sh

# Space-separated client MACs to protect. Leave empty to disable exclusions.
# Example: EXCLUDE_MACS="AA:BB:CC:DD:EE:01 AA:BB:CC:DD:EE:02"
# For MLO clients, list every link MAC; an MLD address alone does not protect links.
# nohup ./dh_kickmac.sh RANDOM 60 120 0 > /dev/null 2>&1 &
EXCLUDE_MACS=""

IWCONFIG=$(command -v iwconfig)
WLANCONFIG=$(command -v wlanconfig)

RAN=$1
MIN_SL=${2:-1}
MAX_SL=${3:-5}
CACHE_CLEAR=$4

if [ -z "$RAN" ] || [ -z "$CACHE_CLEAR" ]; then
    echo "Usage: $0 [RANDOM|ALL] [MIN_SLEEP] [MAX_SLEEP] [CACHE_CLEAR (1 or 0)]"
    exit 1
fi

if [ "$RAN" != "RANDOM" ] && [ "$RAN" != "ALL" ]; then
    echo "Error: '$RAN' is an invalid argument. Use RANDOM or ALL."
    exit 1
fi

# Normalize case and whitespace once at startup. Match full MACs, not substrings.
EXCLUDE_MACS=$(printf '%s\n' "$EXCLUDE_MACS" | tr '[:lower:]' '[:upper:]' | xargs)
for EXCLUDED_MAC in $EXCLUDE_MACS; do
    if ! printf '%s\n' "$EXCLUDED_MAC" | awk -F: '
        NF != 6 { exit 1 }
        { for (i = 1; i <= NF; i++) if ($i !~ /^[0-9A-F][0-9A-F]$/) exit 1 }
    '; then
        echo "Error: invalid excluded MAC '$EXCLUDED_MAC'." >&2
        exit 1
    fi
done

while true; do
    if [ "$CACHE_CLEAR" = "1" ]; then
        reload_cli /tmp/hostapd_socket delete_client_cache sec
        echo "Sec Auth Cache Cleared"
    fi

    IFSALL=$($IWCONFIG 2>/dev/null | grep -i ESSID | cut -d" " -f 1 | xargs)

    for itr in $IFSALL; do
        CLIENTS=$($WLANCONFIG "$itr" list 2>/dev/null | awk '/^[0-9A-Fa-f][0-9A-Fa-f]:/ {print toupper($1)}')

        for CLIENT_MAC in $CLIENTS; do
            # Check exclusions before random selection and before launching any kick.
            case " $EXCLUDE_MACS " in
                *" $CLIENT_MAC "*)
                    echo "Skipping excluded MAC $CLIENT_MAC on $itr"
                    continue
                    ;;
            esac

            if [ "$RAN" = "RANDOM" ]; then
                RND=$(hexdump -n 1 -e '1/1 "%u"' /dev/urandom 2>/dev/null)
                if [ $((RND % 2)) -eq 0 ]; then
                    echo "Random Kickmac $CLIENT_MAC on $itr"
                    iwpriv "$itr" kickmac "$CLIENT_MAC" &
                fi
            else
                echo "ALL Kickmac $CLIENT_MAC on $itr"
                iwpriv "$itr" kickmac "$CLIENT_MAC" &
            fi
        done
        # Finish this interface's concurrent kicks before processing the next.
        wait
    done

    RND_SLEEP=$(hexdump -n 2 -e '1/2 "%u"' /dev/urandom 2>/dev/null)
    SPREAD=$((MAX_SL - MIN_SL + 1))
    SLEEP_TIME=$(( (RND_SLEEP % SPREAD) + MIN_SL ))

    echo "Iteration complete. Sleeping for ${SLEEP_TIME}s..."
    sleep "$SLEEP_TIME"
done
