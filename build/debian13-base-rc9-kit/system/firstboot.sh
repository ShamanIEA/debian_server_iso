#!/bin/bash
set -Eeuo pipefail
umask 077
MAG=/usr/local/sbin/deb-mag
[[ ! -e $MAG/log/firstboot.done ]] || exit 0
# Open console explicitly. Never send the password to stdout/journald.
exec 3>/dev/tty1
password=$(/usr/bin/python3 - <<'PASSWORD'
import secrets
alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789'
special = '!@#$%'
parts = [''.join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4)]
parts.append(''.join(secrets.choice(special) for _ in range(4)))
print('-'.join(parts))
PASSWORD
)
printf 'root:%s\n' "$password" | chpasswd
# Wait only a bounded time for DHCP. No external network required.
addr=''
for ((i=0;i<15;i++)); do
    addr=$(ip -4 -o addr show scope global | awk 'NR==1 {print $4}')
    [[ -z $addr ]] || break
    sleep 1
done
internet=OFFLINE
if timeout 6 curl -4 -fsS --max-time 5 https://deb.debian.org/ -o /dev/null; then internet=OK; fi
fw=CHECK
if iptables -S INPUT | grep -q '^-P INPUT DROP$'; then fw=ACTIVE; fi
# Once-only marker written before display. No plaintext on persistent storage.
: > "$MAG/log/firstboot.done"
: > /run/deb-mag-welcome-visible
printf '\033[2J\033[HDEBIAN 13 BASE | v1.0.0-rc.9\n----------------------------------------\nHostname: %s\nIPv4: %s\nIPv6: DISABLED\nInternet: %s\nSSH port: 52526\nFirewall: %s\nSwap: %s\nIPv4 setup: ipv4-setting\nManagement: deb-mag-help\n----------------------------------------\n\033[1;31mWARNING: SAVE THE PASSWORD OR CHANGE IT!\nHidden after login or reboot.\nAfter login: users-setting or passwd.\033[0m\n----------------------------------------\nUsername: root\nPassword: %s\n' "$(hostname)" "${addr:-NOT CONFIGURED}" "$internet" "$fw" "$(free -h | awk '/^Swap:/ {print $2}')" "$password" >&3
unset password
exec 3>&-
