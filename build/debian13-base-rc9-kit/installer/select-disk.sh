#!/bin/sh
set -eu
. /usr/share/debconf/confmodule
stop() {
    logger -t deb-base "STOP: $*"
    printf '\nDEBIAN BASE: INSTALLATION STOPPED\n%s\n' "$*" >/dev/tty1 || :
    # Fail closed: never let partman continue with an ambiguous selection.
    while :; do sleep 60; done
}
set -- $(list-devices disk)
[ "$#" -eq 1 ] || stop 'Exactly one target disk required. See installer log.'
disk=$1
[ -b "$disk" ] || stop 'Target is not a block device.'
case "$disk" in /dev/sd*|/dev/vd*|/dev/xvd*|/dev/nvme*n*|/dev/hd*) ;; *) stop 'Unsupported target disk.';; esac
# Booting this installer authorizes automatic repartitioning of the selected disk.
name=${disk##*/}
sectors=$(cat "/sys/class/block/$name/size") || stop 'Cannot read disk size.'
[ "$sectors" -ge 20971520 ] || stop 'Target disk smaller than 10 GiB.'
if [ -d /sys/firmware/efi ]; then label=gpt; else
    [ "$sectors" -lt 4294967296 ] || stop 'BIOS disk >= 2 TiB unsupported; use UEFI.'
    label=msdos
fi
db_set partman-partitioning/default_label "$label"
db_set partman-partitioning/choose_label "$label"
db_set partman-auto/disk "$disk"
db_set grub-installer/bootdev "$disk"
logger -t deb-base "Selected disk $disk ($label); all existing data on this disk will be erased"
