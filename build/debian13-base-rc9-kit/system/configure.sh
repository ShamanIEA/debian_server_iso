#!/bin/bash
set -Eeuo pipefail
export DEBIAN_FRONTEND=noninteractive LC_ALL=C NEEDRESTART_MODE=l APT_LISTCHANGES_FRONTEND=none
base=/var/lib/deb-base-install
payload=$base/payload
mag=/usr/local/sbin/deb-mag
trap 'echo "DEB-BASE target configuration failed at line $LINENO" >&2' ERR
# Keep services from running in the installer chroot.
policy=/usr/sbin/policy-rc.d
if [[ -e $policy ]]; then cp "$policy" "$base/policy.original"; fi
printf '#!/bin/sh\nexit 101\n' > "$policy"
chmod 755 "$policy"
cat <<'SEEDS' | debconf-set-selections
iptables-persistent iptables-persistent/autosave_v4 boolean false
iptables-persistent iptables-persistent/autosave_v6 boolean false
iperf3 iperf3/start_daemon boolean false
unattended-upgrades unattended-upgrades/enable_auto_updates boolean false
apt-listchanges apt-listchanges/frontend select text
apt-listchanges apt-listchanges/confirm boolean false
SEEDS
install -d -m 755 /etc/apt/keyrings
install -m 644 "$base/repo/repo-key.gpg" /etc/apt/keyrings/deb-base-offline.gpg
printf 'deb [signed-by=/etc/apt/keyrings/deb-base-offline.gpg] file:%s/repo ./\n' "$base" > "$base/offline.list"
mkdir -p "$base/lists/partial" "$base/empty-sourceparts"
opts=(-o "Dir::Etc::sourcelist=$base/offline.list" -o "Dir::Etc::sourceparts=$base/empty-sourceparts" -o "Dir::State::lists=$base/lists" -o Dir::Cache::pkgcache= -o Dir::Cache::srcpkgcache= -o APT::Get::List-Cleanup=0)
echo "[DEB-BASE] Verify and index signed offline repository"
apt-get "${opts[@]}" -o APT::Update::Error-Mode=any update
echo "[DEB-BASE] Install requested packages and dependencies"
mapfile -t requested < "$base/repo/requested-packages.txt"
[[ ${#requested[@]} -eq 105 ]]
[[ $(sha256sum "$base/repo/requested-packages.txt" | cut -d' ' -f1) == $(sha256sum "$payload/system/requested-packages.txt" | cut -d' ' -f1) ]]
packages=("${requested[@]}")
# The current signed snapshot carries both CPU vendors' packages.
case $(awk -F ': *' '/^vendor_id[[:space:]]*:/ {print $2; exit}' /proc/cpuinfo) in
    GenuineIntel) packages+=(iucode-tool intel-microcode) ;;
    AuthenticAMD) packages+=(amd64-microcode) ;;
    *) echo "[DEB-BASE] No matching Intel/AMD CPU vendor; microcode not selected" ;;
esac
# Enable Recommends consistently on the target, also after the installation.
printf '%s\n' 'APT::Install-Recommends "true";' 'APT::Install-Suggests "false";' > /etc/apt/apt.conf.d/99zz-deb-base-recommends
# Update the complete installed target, not the installer runtime. Refuse removals.
apt-get "${opts[@]}" -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold -y --install-recommends -o APT::Install-Suggests=false --no-remove install "${packages[@]}"
apt-get "${opts[@]}" -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold -y --install-recommends -o APT::Install-Suggests=false --no-remove dist-upgrade
apt-get "${opts[@]}" check
read -r abi < "$base/repo/kernel-abi.txt"
[[ $abi =~ ^6\.12\.[0-9]+\+deb13(\.[0-9]+)?-amd64$ ]]
mapfile -t installed_kernels < <(dpkg-query -W -f='${db:Status-Status} ${Package}\n' 'linux-image-[0-9]*' 2>/dev/null | awk '$1=="installed" {print $2}')
[[ ${#installed_kernels[@]} -eq 1 && ${installed_kernels[0]} == "linux-image-$abi" ]]
[[ -s /boot/vmlinuz-$abi && -s /boot/initrd.img-$abi && -d /usr/src/linux-headers-$abi ]]
for package in "${packages[@]}"; do
    [[ $(dpkg-query -W -f='${db:Status-Status}' "$package") == installed ]]
done
# Every installed binary package must match a version in the authenticated snapshot.
mkdir -p /var/log/installer
install -m 644 "$base/repo/packages-manifest.tsv" /var/log/installer/deb-base-snapshot-packages.tsv
install -m 644 "$base/repo/requested-packages.txt" /var/log/installer/deb-base-requested-packages.txt
install -m 644 "$base/repo/kernel-abi.txt" /var/log/installer/deb-base-kernel-abi.txt
dpkg-query -W -f='${db:Status-Status}\t${Package}\t${Version}\n' | awk -F '\t' '$1=="installed" {print $2 "\t" $3}' | sort >/var/log/installer/deb-base-installed-packages.tsv
awk -F '\t' 'NR==FNR {v[$1]=$2; next} !($1 in v) || v[$1]!=$2 {print "Unexpected installed version: " $0 " expected " v[$1] > "/dev/stderr"; bad=1} END {exit bad}' "$base/repo/packages-manifest.tsv" /var/log/installer/deb-base-installed-packages.tsv
echo "[DEB-BASE] Configure accounts, locale and network"
# Explicitly leave security tools installed but inactive. Keep manual APT usable.
install -m 644 "$payload/system/99zz-deb-base-periodic.conf" /etc/apt/apt.conf.d/99zz-deb-base-periodic
install -d /etc/apt/listchanges.conf.d
install -m 644 "$payload/system/listchanges.conf" /etc/apt/listchanges.conf.d/99-deb-base.conf
systemctl disable fail2ban.service unattended-upgrades.service apt-daily.timer apt-daily-upgrade.timer
for unit in fail2ban.service unattended-upgrades.service apt-daily.timer apt-daily-upgrade.timer; do
    state=$(systemctl is-enabled "$unit" 2>/dev/null || true)
    [[ $state == disabled || $state == masked ]]
done
[[ $(apt-config shell PERIODIC APT::Periodic::Enable) == "PERIODIC='0'" ]]
[[ $(apt-config shell UPGRADE APT::Periodic::Unattended-Upgrade) == "UPGRADE='0'" ]]
# Keep root locked until unique password is generated at the local console.
passwd -l root
printf 'debian-base\n' > /etc/hostname
printf '127.0.0.1 localhost\n127.0.1.1 debian-base\n::1 localhost ip6-localhost ip6-loopback\n' > /etc/hosts
printf 'en_US.UTF-8 UTF-8\nru_RU.UTF-8 UTF-8\n' > /etc/locale.gen
locale-gen
update-locale LANG=en_US.UTF-8
printf 'LANG=en_US.UTF-8\n' > /etc/locale.conf
ln -sf /usr/share/zoneinfo/Europe/Moscow /etc/localtime
printf 'Europe/Moscow\n' > /etc/timezone
cat > /etc/default/keyboard <<'KEYBOARD'
XKBMODEL="pc105"
XKBLAYOUT="us,ru"
XKBVARIANT=","
XKBOPTIONS="grp:alt_shift_toggle"
BACKSPACE="guess"
KEYBOARD
# Use a single network manager and fixed public DNS.
install -d /etc/systemd/network /etc/systemd/resolved.conf.d /etc/sysctl.d /etc/iptables /etc/ssh/sshd_config.d
printf 'auto lo\niface lo inet loopback\n' > /etc/network/interfaces
# No other installer-generated interface snippets should compete.
if [[ -d /etc/network/interfaces.d ]]; then find /etc/network/interfaces.d -maxdepth 1 -type f -delete; fi
install -m 644 "$payload/deb-mag/templates/network/20-deb-mag-default.network" /etc/systemd/network/
install -m 644 "$payload/deb-mag/templates/network/60-deb-mag.conf" /etc/systemd/resolved.conf.d/
ln -sfn /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
install -m 644 "$payload/deb-mag/templates/system/90-deb-mag-ipv6.conf" /etc/sysctl.d/
install -m 644 "$payload/system/deb-base-sysctl.conf" /etc/sysctl.d/91-deb-base.conf
systemctl disable networking.service 2>/dev/null || true
systemctl enable systemd-networkd.service systemd-resolved.service systemd-timesyncd.service
systemctl disable systemd-networkd-wait-online.service 2>/dev/null || true
update-alternatives --set iptables /usr/sbin/iptables-nft
update-alternatives --set ip6tables /usr/sbin/ip6tables-nft
install -m 600 "$payload/deb-mag/templates/firewall/rules.v4" /etc/iptables/rules.v4
install -m 600 "$payload/deb-mag/templates/firewall/rules.v6" /etc/iptables/rules.v6
systemctl disable nftables.service 2>/dev/null || true
systemctl enable netfilter-persistent.service
install -m 644 "$payload/deb-mag/templates/ssh/00-deb-mag.conf" /etc/ssh/sshd_config.d/
# Fresh host keys unique to each install. No host keys from builder are copied.
ssh-keygen -A
mkdir -p /run/sshd
/usr/sbin/sshd -t
systemctl disable ssh.socket 2>/dev/null || true
systemctl enable ssh.service
# Disable automatic SSH sockets over AF_VSOCK/AF_UNIX; keep TCP ssh.service.
install -d -m 755 /etc/default/grub.d
install -m 644 "$payload/system/90-deb-mag-ssh.cfg" /etc/default/grub.d/90-deb-mag-ssh.cfg
echo "[DEB-BASE] Update installed GRUB configuration"
update-grub
echo "[DEB-BASE] Install deb-mag and first-boot services"
install -d -m 755 "$mag"
cp -r "$payload/deb-mag/." "$mag/"
chown -R root:root "$mag"
chmod -R go-w "$mag"
find "$mag/scripts" -maxdepth 1 -type f -exec chmod 755 {} +
chmod 700 "$mag/config" "$mag/backup" "$mag/log"
find "$mag/config" -type f -exec chmod 600 {} +
rm -f "$mag/log/firstboot.done"
for script in "$mag/scripts/"*; do
    [[ -f $script ]] || continue
    name=${script##*/}
    [[ $name != *.sh ]] || continue
    ln -sfn "deb-mag/scripts/$name" "/usr/local/sbin/$name"
done
install -m 755 "$payload/system/firstboot.sh" "$mag/scripts/firstboot.sh"
install -m 755 "$payload/system/hide-welcome.sh" "$mag/scripts/hide-welcome.sh"
# Local console login timeout; leave SSH LoginGraceTime unchanged.
if grep -Eq '^[[:space:]]*LOGIN_TIMEOUT[[:space:]]+' /etc/login.defs; then
    sed -i -E 's/^[[:space:]]*LOGIN_TIMEOUT[[:space:]]+.*/LOGIN_TIMEOUT 120/' /etc/login.defs
else
    printf '\nLOGIN_TIMEOUT 120\n' >> /etc/login.defs
fi
install -m 644 "$payload/system/deb-mag-firstboot.service" /etc/systemd/system/
install -d /etc/systemd/system/getty@tty1.service.d
install -m 644 "$payload/system/getty-override.conf" /etc/systemd/system/getty@tty1.service.d/90-deb-base.conf
systemctl enable deb-mag-firstboot.service
# Root shell and generic skeleton; history is root-only and contains safe commands.
for name in .bashrc .profile .inputrc .nanorc .tmux.conf; do
    install -m 644 "$payload/root/$name" "/root/$name"
    install -m 644 "$payload/root/$name" "/etc/skel/$name"
done
install -m 600 "$payload/root/.bash_history" /root/.bash_history
install -d -m 700 /root/scripts /root/.ssh
install -d /etc/systemd/journald.conf.d /etc/systemd/coredump.conf.d
install -m 644 "$payload/system/journald.conf" /etc/systemd/journald.conf.d/60-deb-base.conf
install -m 644 "$payload/system/coredump.conf" /etc/systemd/coredump.conf.d/60-deb-base.conf
install -m 644 "$payload/system/deb-mag.logrotate" /etc/logrotate.d/deb-mag
systemctl enable fstrim.timer cron.service
systemctl disable iperf3.service sysstat.service sysstat-collect.timer sysstat-summary.timer apt-daily.timer apt-daily-upgrade.timer 2>/dev/null || true
# QEMU guest agent uses a virtio port; package provides its activation mechanism.
# Replace installation-only sources with original Debian repositories.
: > /etc/apt/sources.list
find /etc/apt/sources.list.d -maxdepth 1 -type f \( -name '*.list' -o -name '*.sources' \) -delete
install -m 644 "$payload/system/debian.sources" /etc/apt/sources.list.d/debian.sources
rm -f /etc/apt/keyrings/deb-base-offline.gpg
apt-get clean
if [[ -e $base/policy.original ]]; then mv "$base/policy.original" "$policy"; else rm -f "$policy"; fi
echo "[DEB-BASE] RC9 VALIDATION START"
"$mag/scripts/deb-mag-help" --validate
audit=$(dpkg --audit)
if [[ -n $audit ]]; then printf '%s\n' "$audit" >&2; exit 1; fi
echo "[DEB-BASE] RC9 VALIDATION OK: 105 requested packages; one target kernel; automatic services disabled"
printf 'Debian13-Base v1.0.0-rc.9 target configured\n'
