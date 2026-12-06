DEBIAN 13 BASE — v1.0.0-rc.9 BUILD KIT
=======================================
Input: tested RC.8 ISO with SHA256:
795b77d531e8b030dabf96cb2b26c34cd8e1a6b1a404d843b2ce66300e27d176

Extract this archive into T:\torrents\iso\linux\Debian13-Base\build.
On .245 (pleks):

BASE=/mnt/data/torrents/iso/linux/Debian13-Base
mkdir -p "$BASE/logs"
set -o pipefail
bash "$BASE/build/debian13-base-rc9-kit/build-iso.sh" 2>&1 | tee "$BASE/logs/build-iso-rc9.log"
echo "EXIT CODE: $?"

The builder requires network access to official Debian repositories and Docker
Hub. It runs in a disposable Debian 13 container, network trash, 4 CPUs,
32 GiB work tmpfs. No host packages are installed or upgraded, no Docker socket
is passed to the container, no privileged mode. RC.8 is never overwritten.
The output name is Debian13-Base-v1.0.0-rc.9-amd64-unattended-offline.iso.
If the output or .partial already exists, the builder refuses to overwrite it.

PACKAGE REFRESH
---------------
The requested list contains exactly 105 packages, including udev. The target
repository is freshly resolved using signed trixie/trixie-updates/trixie-security
indexes. No backports/testing/third-party repos. Both CPU vendors' microcode
packages are included in the repository; installation chooses the CPU vendor.
The resolver covers BIOS/UEFI x Intel/AMD. It also refreshes the names from the
old flat repo and CD indexes, except obsolete version-specific kernel names.
Optional CD packages and former dependencies may remain in the snapshot without
being installed. It verifies all four local-only APT simulation plans and every
DEB acquired by APT from the new signed file: repository. This tests package
resolution and acquisition, not an actual OS install. Signing uses a fresh
build-local key; the private key is destroyed. The ISO and key are trusted
as a custom medium, not an official Debian ISO. Official upstream package
hashes/signatures are checked by APT at download.

The standard main CD index is refreshed and its files share content with the
new flat repository via xorriso clone. D-I vmlinuz, all .udebs, the installer
firmware directory and non-main CD indexes are retained unchanged. These are
installer assets, not a claim that every boot-media component is current.
Target packages, including any installed firmware, are upgraded offline to the
new snapshot. The final validation checks exact installed versions, 105 requests,
one stable 6.12 target kernel with matching headers, dpkg/APT state and disabled
services. The build rejects unavailable packages, mismatched kernel or header
versions, unresolved dependencies, or changes outside the protected file set.
A package can be unavailable or require a new dependency not anticipated by the
old media; in that case send the build log rather than bypassing verification.

fail2ban and unattended-upgrades are installed and disabled; APT automatic
periodic operations and timers are disabled. apt-listchanges is noninteractive
while installing and text/confirm=0 for later manual updates. No new VPN tunnel
or network port is configured. Existing disk recipe and 30 deb-mag commands
are preserved. LOGIN_TIMEOUT 120 and once-only first password are preserved.

INSTALLER UI
------------
TTY1: 30/70 stage list and live syslog. Green OK, yellow RUN, cyan waiting,
red for explicit custom failures. Timer below the progress bar, using uptime.
TTY2/3: diagnostic shells. TTY4: original D-I newt screen. Narrow screens use
one column. The observer never modifies the underlying syslog; if awk fails,
TTY1 falls back to tail. Completion requires the final validation marker, not a
clock estimate. Elapsed time is recorded at final validation, immediately before
D-I saves logs and reboots (not power-on to first login).

OUTPUTS
-------
ISO, .sha256, .boot.txt, .packages.tsv (snapshot package versions), .changes.tsv
(RC8 -> RC9 changed package versions), .snapshot.txt (UTC creation timestamp).
On the installed system:
  /var/log/installer/syslog
  /var/log/installer/deb-base-install-seconds
  /var/log/installer/deb-base-installed-packages.tsv
  /var/log/installer/deb-base-snapshot-packages.tsv
  /var/log/installer/deb-base-requested-packages.txt
  /var/log/installer/deb-base-kernel-abi.txt

VALIDATION STATUS
-----------------
179 source regression tests passed locally, including BusyBox AWK rendering,
synthetic CPIO and CD indexes. Real RC8 BIOS and UEFI logs were rendered through
the actual renderer; they correctly stop short of RC9 validation. Shell syntax
and menu validation passed. ShellCheck and actual ISO/source-index/online APT
checks will run in the builder. Actual RC9 ISO compilation and VM installation
were NOT executed here: the source ISO and official package downloads are on
.245, not in this environment. Test BIOS and UEFI with network disconnected.

After installation (root):
  uname -r
  dpkg -l 'linux-image-*' 'linux-headers-*'
  dpkg --audit
  apt-get check
  deb-mag-check
  systemctl is-enabled fail2ban unattended-upgrades apt-daily.timer apt-daily-upgrade.timer
  systemctl is-active fail2ban unattended-upgrades
  apt-config dump | grep 'APT::Periodic'
  cat /var/log/installer/deb-base-install-seconds
  wc -l /var/log/installer/deb-base-requested-packages.txt
Expected 105 requests, one target ABI, empty dpkg audit, successful apt check,
disabled services/timers and no active security update/fail2ban service.
