DEBIAN13-BASE 1.0.0-rc.8 — experimental build kit
================================================
Base image: RC.7, SHA256 164d482e3da945a64b928c6b2619b3d838924c6bb6ef816d37a1b90b4da2b197
Source image is never overwritten. Build runs in RAM using the existing Docker workflow.

Scope authorized for RC.8:
* Remove /install.amd/xen (separate Xen PV installer); no ordinary kernel driver removal.
* Replace the five old CD kernel/header DEBs and, if indexed, old linux-kbuild with matching 6.12.118 packages already in the signed repository. xorriso clones their extents instead of duplicating bytes. The regular D-I vmlinuz, initrd.gz and all udebs remain byte-identical.
* Verify every original CD Release digest, including absent plain Packages via compressed contents. Recompute the affected index digests, verify every indexed package, and regenerate md5sum.txt.
* The existing separate signed offline repository, its signing key, indexes and all 372 DEBs are byte-identical. No additional trust bypass or signing key is introduced. Refuse an unexpected signed CD Release/by-hash layout.
* Guarded runtime patch of base-installer 1.226 library.sh, without changing its udeb. For CD mode use apt-cdrom add rather than apt-get update and fail explicitly if scanning or kernel resolution fails. Non-CD behavior unchanged. This is a candidate correction; real installer logs required.
* CPU-vendor-specific microcode installation during the verified offline APT phase. Local DEBs from the pinned input ISO; iucode-tool for Intel. Verify installed status and apt-get check. Confirm later hw-detect no longer fails.
* UseHostname=no in DHCPv4/6 generated and default network profiles. Other network behavior unchanged.
* RC7 password and four console mappings unchanged. Preserve all 30 commands. The phase/status dashboard is not implemented in this release.
* The upstream missing debconf initrd template warning is not suppressed: current base-installer explicitly falls back to do_initrd=yes. No initramfs trigger disabled merely for speed.

Build:
Extract the kit to T:\torrents\iso\linux\Debian13-Base\build
On .245 (pleks):
BASE=/mnt/data/torrents/iso/linux/Debian13-Base
set -o pipefail
bash "$BASE/build/debian13-base-rc8-kit/build-iso.sh" 2>&1 | tee "$BASE/logs/build-iso-rc8.log"
echo "EXIT CODE: $?"

Source and its .sha256 must be present in $BASE/images. All existing files are checked against the exact audited RC7 SHA256. The builder refuses output overwrite, and writes RC8 only after verification. Unexpected real index formats/dependencies/Contents references or base-installer structure cause a build failure rather than an unsafe image.

Acceptance (not performed locally): boot BIOS and UEFI, reinstall over each other with no prompts; review /var/log/installer/syslog for APT update errors and microcode installation; dpkg --audit; apt-get check; dpkg -l | grep -E 'linux-image|linux-headers|microcode|iucode'; ls -lh /boot; uname -r; deb-mag-check; DHCP hot-add and hostname warning; password visibility after timeout/reboot; existing four VT mappings.

Size ~602 MiB is an estimate based on audit-rc8.log, not a produced ISO. Real size, shared extents, Release correctness and boot metadata are checked on .245. No real ISO build or VM install was performed in the preparation environment. ShellCheck is run in the Docker builder.
