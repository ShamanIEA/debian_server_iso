#!/bin/bash
set -eu
umask 077
exec 9>/run/deb-mag-welcome.lock
flock -x 9
[[ -e /run/deb-mag-welcome-visible ]] || exit 0
printf '\033[3J\033[2J\033[H' > /dev/tty1
rm -f /run/deb-mag-welcome-visible
