#!/bin/sh
set -eu
logger -t deb-base '[1/3] Copying signed offline repository and configuration'
mkdir -p /target/var/lib/deb-base-install
cp -r /cdrom/deb-base/repo /target/var/lib/deb-base-install/
cp -r /cdrom/deb-base/payload /target/var/lib/deb-base-install/
logger -t deb-base '[2/3] Installing packages and configuring Debian13-Base (Alt+F1: progress; Alt+F4: installer)'
if ! in-target /bin/bash /var/lib/deb-base-install/payload/system/configure.sh; then
    logger -t deb-base 'STOP: RC9 target configuration failed'
    exit 1
fi
rootdev=$(awk '$2=="/target" {print $1; exit}' /proc/mounts)
[ -b "$rootdev" ]
in-target tune2fs -L DEB13BASE "$rootdev"
rm -rf /target/var/lib/deb-base-install
logger -t deb-base '[3/3] Custom configuration complete; Debian Installer will finish and reboot'
