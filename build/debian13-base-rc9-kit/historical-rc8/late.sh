#!/bin/sh
set -eu
logger -t deb-base "[1/3] Copying signed offline repository and configuration"
mkdir -p /target/var/lib/deb-base-install
# Copy only the custom payload; original Debian media remains unchanged.
cp -r /cdrom/deb-base/repo /target/var/lib/deb-base-install/
cp -r /cdrom/deb-base/payload /target/var/lib/deb-base-install/
# Copy the existing CD microcode packages; the signed custom repository is unchanged.
mkdir -p /target/var/lib/deb-base-install/microcode
cp /cdrom/pool/non-free-firmware/i/intel-microcode/intel-microcode_3.20260925.1~deb13u1_amd64.deb /target/var/lib/deb-base-install/microcode/
cp /cdrom/pool/non-free-firmware/a/amd64-microcode/amd64-microcode_3.20250311.1_amd64.deb /target/var/lib/deb-base-install/microcode/
cp /cdrom/pool/main/i/iucode-tool/iucode-tool_2.3.1-3_amd64.deb /target/var/lib/deb-base-install/microcode/
logger -t deb-base "[2/3] Installing packages and configuring Debian13-Base (Alt+F1: live log; Alt+F4: installer)"
in-target /bin/bash /var/lib/deb-base-install/payload/system/configure.sh
# Keep the root filesystem label for identification; it does not prevent reinstalling.
rootdev=$(awk '$2=="/target" {print $1; exit}' /proc/mounts)
[ -b "$rootdev" ]
in-target tune2fs -L DEB13BASE "$rootdev"
rm -rf /target/var/lib/deb-base-install
logger -t deb-base "[3/3] Custom configuration complete; Debian Installer will finish and reboot"
