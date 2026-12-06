#!/bin/sh
# Late finish-install hook, before D-I saves the installation logs.
set -eu
fail() { logger -t deb-base "STOP: RC9 final validation failed: $*"; exit 1; }
in-target apt-get check || fail 'APT dependency check'
audit=$(chroot /target dpkg --audit) || fail 'dpkg audit command'
[ -z "$audit" ] || fail 'dpkg audit reported incomplete packages'
dir=/target/var/log/installer
chroot /target dpkg-query -W -f='${db:Status-Status}\t${Package}\t${Version}\n' > /tmp/deb-base-final-packages || fail 'dpkg package inventory'
awk -F '\t' '$1=="installed" {print $2 "\t" $3}' /tmp/deb-base-final-packages | sort > "$dir/deb-base-installed-packages.tsv"
rm -f /tmp/deb-base-final-packages
awk -F '\t' 'NR==FNR {v[$1]=$2; next} !($1 in v) || v[$1]!=$2 {print "Unexpected installed version: " $0 " expected " v[$1] > "/dev/stderr"; bad=1} END {exit bad}' "$dir/deb-base-snapshot-packages.tsv" "$dir/deb-base-installed-packages.tsv" || fail 'snapshot version mismatch'
awk -F '\t' 'NR==FNR {v[$1]=1; next} !($1 in v) {print "Missing requested package: " $1 > "/dev/stderr"; bad=1} END {exit bad}' "$dir/deb-base-installed-packages.tsv" "$dir/deb-base-requested-packages.txt" || fail 'missing requested packages'
read -r abi < "$dir/deb-base-kernel-abi.txt"
[ "$(awk -F '\t' '$1 ~ /^linux-image-[0-9]/ {print $1}' "$dir/deb-base-installed-packages.tsv")" = "linux-image-$abi" ] || fail 'unexpected target kernel'
for unit in fail2ban.service unattended-upgrades.service apt-daily.timer apt-daily-upgrade.timer; do
    state=$(chroot /target systemctl is-enabled "$unit" 2>/dev/null || true)
    case "$state" in disabled|masked) ;; *) fail "$unit enabled ($state)";; esac
done
if [ -r /run/deb-base-ui.start ]; then
    read -r start </run/deb-base-ui.start
    read -r now rest </proc/uptime
    case "$start" in ''|*[!0-9]*) ;; *)
        elapsed=$((${now%%.*} - start))
        printf '%s\n' "$elapsed" >"$dir/deb-base-install-seconds"
        logger -t deb-base "RC9 total installer elapsed: $elapsed seconds"
        ;; esac
fi
logger -t deb-base 'RC9 FINAL VALIDATION OK'
