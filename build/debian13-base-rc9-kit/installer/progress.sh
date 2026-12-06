#!/bin/sh
# Independent display, never owns installer state. PID 1 starts it on tty1.
export LC_ALL=C
log=/var/log/syslog
while [ ! -f "$log" ]; do sleep 1; done
if ! command -v awk >/dev/null 2>&1 || ! command -v stty >/dev/null 2>&1; then
    exec /usr/bin/tail -f "$log"
fi
mkdir -p /run
startfile=/run/deb-base-ui.start
read -r up rest </proc/uptime
start=${up%%.*}
if [ -r "$startfile" ]; then read -r start <"$startfile"; else printf '%s\n' "$start" >"$startfile"; fi
case "$start" in ''|*[!0-9]*) start=${up%%.*};; esac
mode=BIOS
[ ! -d /sys/firmware/efi ] || mode=UEFI
printf '\033[?25l\033[2J'
trap 'printf "\033[0m\033[?25h"; exit 0' HUP INT TERM
while :; do
    size=$(stty size </dev/tty1 2>/dev/null) || size='25 80'
    set -- $size
    rows=${1:-25}; cols=${2:-80}
    case "$rows:$cols" in *[!0-9:]*) rows=25; cols=80;; esac
    [ "$rows" -gt 0 ] || rows=25
    [ "$cols" -gt 0 ] || cols=80
    read -r up rest </proc/uptime
    elapsed=$((${up%%.*} - start))
    if ! awk -v rows="$rows" -v cols="$cols" -v elapsed="$elapsed" -v mode="$mode" -f /usr/bin/deb-base-ui.awk "$log"; then
        printf '\033[0m\033[?25h\033[2J\033[H'
        exec /usr/bin/tail -f "$log"
    fi
    sleep 1
done
