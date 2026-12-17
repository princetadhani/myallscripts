import ipaddress
import re
import time
import serial

# ==========================================
# 1. CONFIGURATION VARIABLES
# ==========================================
# in case of multiple serial devices run this to kill all:
# cmd:   killall screen 2>/dev/null
SERIAL_PORT = "/dev/cu.usbserial-210"
BAUD_RATE = 9600

# Single Credential Set (Used for both Console and SSH)
USERNAME = "cisco"
PASSWORD = "cisco"

# Base Switch Hostname (last 3 octets of IP will be appended automatically, e.g., -87-168-164)
SWITCH_HOSTNAME = "rfc-shb5-sg300-switch1"
SSH_ALIAS = "sg300s1"

# Toggle to convert the DHCP-assigned IP into a permanent Static IP
CONVERT_DHCP_TO_STATIC = True

# Custom switch setup commands (executed inside 'conf t')
CUSTOM_CONFIG_COMMANDS = [
    "vlan 3705",
    "vlan 3704",
    "interface range gi1-9",
    "switchport mode access",
    "switchport access vlan 3704",
    "no shutdown",
    "exit",
    "interface gi10",
    "switchport mode trunk",
    "lldp management-address automatic",
    "switchport trunk allowed vlan add 3704,3705",
    "no shutdown",
    "exit",
]
# ==========================================


def read_until_prompt(ser, prompts, timeout=15.0):
    """Reads serial output until one of the expected prompt strings appears."""
    buffer = ""
    start = time.time()
    while time.time() - start < timeout:
        if ser.in_waiting:
            chunk = ser.read(ser.in_waiting).decode("utf-8", errors="ignore")
            buffer += chunk
            print(chunk, end="", flush=True)
            for p in prompts:
                if p in buffer:
                    return buffer
        time.sleep(0.1)
    return buffer


def send_line(ser, text):
    """Sends a single carriage return (\\r) line—prevents double-Enter on SG300."""
    ser.write((text + "\r").encode("utf-8"))


def parse_dhcp_network(ip_output):
    """Extracts ONLY a valid DHCP (ip, subnet_mask, gateway) from 'show ip interface'."""
    ip_match = re.search(r"(\d+\.\d+\.\d+\.\d+)/(\d+)\s+vlan\s+1\s+UP/UP\s+DHCP", ip_output)
    gw_match = re.search(r"Gateway IP Address.*?\n-+\s+-+\s+-+\s*\n(\d+\.\d+\.\d+\.\d+)", ip_output, re.DOTALL)

    if not ip_match:
        return None, None, None

    ip_addr = ip_match.group(1)
    prefix = int(ip_match.group(2))
    subnet_mask = str(ipaddress.IPv4Network(f"0.0.0.0/{prefix}").netmask)
    gateway = gw_match.group(1) if gw_match else None

    if ip_addr == "0.0.0.0":
        return None, None, None

    return ip_addr, subnet_mask, gateway


def main():
    print(f"[*] Opening {SERIAL_PORT} at {BAUD_RATE} baud...")
    ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=1)
    time.sleep(1)
    ser.reset_input_buffer()

    # Wake up console (1st Enter)
    send_line(ser, "")
    state = read_until_prompt(
        ser,
        ["User Name:", "Password:", "retry authentication", "password  :", "new password:", "#"],
        timeout=2.5,
    )

    # 2nd Enter if switch is in baud-rate auto-detect mode (always active after factory reset)
    if not state.strip():
        send_line(ser, "")
        state = read_until_prompt(
            ser,
            ["User Name:", "Password:", "retry authentication", "password  :", "new password:", "#"],
            timeout=6.0,
        )

    # Clear stuck password-change prompt if present
    if "password  :" in state or "new password:" in state:
        for _ in range(3):
            send_line(ser, "")
            time.sleep(0.3)
        state = read_until_prompt(ser, ["User Name:", "retry authentication", "#"], timeout=5.0)

    if "retry authentication" in state:
        send_line(ser, "")
        state = read_until_prompt(ser, ["User Name:", "#"], timeout=5.0)

    # Step 1: Prompt-synchronized login + decline forced password change ('N')
    if "User Name:" in state:
        send_line(ser, USERNAME)
        state = read_until_prompt(ser, ["Password:"], timeout=5.0)

    if "Password:" in state:
        send_line(ser, PASSWORD)
        state = read_until_prompt(ser, ["(Y/N)", "Do you want to change", "#", "authentication failed"], timeout=8.0)

        if "authentication failed" in state:
            print("\n[!] Authentication failed. Check USERNAME/PASSWORD and rerun.")
            ser.close()
            return

        if "(Y/N)" in state or "Do you want to change" in state:
            print("\n[*] Answering 'N' to keep default cisco/cisco credentials...")
            send_line(ser, "N")
            state = read_until_prompt(ser, ["#"], timeout=5.0)

    # Only send 'end' if currently inside '(config...)' sub-mode
    if "(config" in state:
        ser.reset_input_buffer()
        send_line(ser, "end")
        read_until_prompt(ser, ["#"], timeout=5.0)

    # Step 2: Enter Global Configuration mode ("conf t") & Enable SSH
    ser.reset_input_buffer()
    send_line(ser, "conf t")
    read_until_prompt(ser, ["(config)#"], timeout=5.0)

    # Generate RSA Key & Enable SSH
    print("\n[*] Generating RSA key...")
    send_line(ser, "crypto key generate rsa")
    rsa_out = read_until_prompt(ser, ["(Y/N)", "(config)#"], timeout=60.0)
    if "(Y/N)" in rsa_out:
        send_line(ser, "Y")
        read_until_prompt(ser, ["(config)#"], timeout=60.0)

    send_line(ser, "ip ssh server")
    read_until_prompt(ser, ["(config)#"], timeout=5.0)

    send_line(ser, "ip ssh password-auth")
    read_until_prompt(ser, ["(config)#"], timeout=5.0)

    # Step 3: Execute custom switch commands (VLAN 3704, gi1-9 access, gi10 trunk)
    for cmd in CUSTOM_CONFIG_COMMANDS:
        send_line(ser, cmd)
        read_until_prompt(ser, ["(config)#", "(config-if)#", "(config-if-range)#"], timeout=5.0)

    send_line(ser, "end")
    read_until_prompt(ser, ["#"], timeout=5.0)

    # Step 4: Poll 'show ip interface' (up to 36s for STP forwarding + DHCP lease)
    dhcp_ip, subnet_mask, gateway_ip = None, None, None
    for attempt in range(12):
        time.sleep(3.0)
        ser.reset_input_buffer()
        send_line(ser, "show ip interface")
        ip_output = read_until_prompt(ser, ["Gateway IP Address"], timeout=5.0)
        ip_output += read_until_prompt(ser, ["#"], timeout=5.0)
        dhcp_ip, subnet_mask, gateway_ip = parse_dhcp_network(ip_output)
        if dhcp_ip:
            break

    display_ip = dhcp_ip if dhcp_ip else "<DHCP_IP_NOT_FOUND>"

    # Build final hostname with last 3 octets appended (e.g. rfc-shb6-sg300-switch1-87-168-164)
    if dhcp_ip:
        last_three_octets = "-".join(dhcp_ip.split(".")[1:])
        final_hostname = f"{SWITCH_HOSTNAME}-{last_three_octets}"
    else:
        final_hostname = SWITCH_HOSTNAME

    # Step 5: Set Hostname + Convert DHCP IP to Static IP cleanly
    print(f"\n\n[*] Setting Hostname to: {final_hostname}")
    send_line(ser, "conf t")
    read_until_prompt(ser, ["(config)#"], timeout=5.0)

    send_line(ser, f"hostname {final_hostname}")
    read_until_prompt(ser, ["(config)#"], timeout=5.0)

    if CONVERT_DHCP_TO_STATIC and dhcp_ip and subnet_mask:
        print(f"[*] Locking in Static IP: {dhcp_ip} / {subnet_mask} (GW: {gateway_ip})...")
        send_line(ser, "interface vlan 1")
        read_until_prompt(ser, ["(config-if)#"], timeout=5.0)

        send_line(ser, "no ip address dhcp")
        dhcp_rm_out = read_until_prompt(ser, ["(Y/N)"], timeout=4.0)
        if "(Y/N)" in dhcp_rm_out:
            send_line(ser, "Y")
            read_until_prompt(ser, ["(config-if)#"], timeout=5.0)

        send_line(ser, f"ip address {dhcp_ip} {subnet_mask}")
        ip_set_out = read_until_prompt(ser, ["(Y/N)"], timeout=4.0)
        if "(Y/N)" in ip_set_out:
            send_line(ser, "Y")
            read_until_prompt(ser, ["(config-if)#"], timeout=5.0)

        send_line(ser, "exit")
        read_until_prompt(ser, ["(config)#"], timeout=5.0)

        if gateway_ip:
            send_line(ser, f"ip default-gateway {gateway_ip}")
            read_until_prompt(ser, ["(config)#"], timeout=5.0)
    elif CONVERT_DHCP_TO_STATIC:
        print("[!] Valid DHCP IP not detected; skipping static IP conversion.")

    send_line(ser, "end")
    read_until_prompt(ser, ["#"], timeout=5.0)

   # Step 6: Brief settle delay for SG300 1.4.0.88 CDB bug, then save
    time.sleep(3.0)
    send_line(ser, "write")
    write_out = read_until_prompt(ser, ["(Y/N)", "FATAL ERROR", "#"], timeout=10.0)
    if "(Y/N)" in write_out:
        send_line(ser, "Y")
        write_out = read_until_prompt(ser, ["Copy succeeded", "FATAL ERROR", "SYSTEM RESET", "#"], timeout=20.0)

    if "FATAL ERROR" in write_out or "SYSTEM RESET" in write_out:
        print("\n\n[!] Switch crashed and rebooted during 'write' (known SG300 1.4.0.88 bug). Rerun after it finishes booting.")
        ser.close()
        return

    ser.close()
    print(f"\n\n[+] Switch onboarding complete! Hostname: {final_hostname} | Static IP: {display_ip}\n")

    # Step 7: Output both the direct SSH command and ~/.ssh/config entry
    direct_ssh_cmd = (
        f"ssh -o KexAlgorithms=+diffie-hellman-group1-sha1 "
        f"-o HostKeyAlgorithms=+ssh-rsa -c aes128-cbc {USERNAME}@{display_ip}"
    )

    ssh_config_block = f"""Host {SSH_ALIAS}
    HostName {display_ip}
    User {USERNAME}
    KexAlgorithms +diffie-hellman-group1-sha1
    HostKeyAlgorithms +ssh-rsa
    Ciphers +aes128-cbc"""

    print("=" * 65)
    print("1) Direct SSH Command (run immediately from terminal):")
    print("=" * 65)
    print(direct_ssh_cmd)
    print("\n" + "=" * 65)
    print("2) Optional ~/.ssh/config entry:")
    print("=" * 65)
    print(ssh_config_block)
    print("=" * 65)


if __name__ == "__main__":
    main()