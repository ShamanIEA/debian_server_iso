#!/usr/bin/env bash
set -Eeuo pipefail
BASE=${1:-/mnt/data/torrents/iso/linux/Debian13-Base}
KIT="$BASE/build/debian13-base-rc9-kit"
ISO=Debian13-Base-v1.0.0-rc.8-amd64-unattended-offline.iso
OUT=Debian13-Base-v1.0.0-rc.9-amd64-unattended-offline.iso
for f in "$KIT/build-image.py" "$KIT/system/requested-packages.txt" "$KIT/test-kit.sh" "$BASE/images/$ISO" "$BASE/images/$ISO.sha256"; do
    [[ -s $f ]] || { echo "Missing $f" >&2; exit 1; }
done
[[ ! -e "$BASE/images/$OUT" && ! -e "$BASE/images/$OUT.partial" ]] || { echo "Output exists: $OUT" >&2; exit 1; }
docker run --rm -i --name debian13-rc9-builder \
    --label com.centurylinklabs.watchtower.enable=false \
    --network trash --cpus 4 --log-driver none \
    --tmpfs /work:rw,exec,nosuid,nodev,size=32g \
    --tmpfs /var/lib/apt/lists:rw,size=1g \
    --tmpfs /var/cache/apt:rw,size=1g \
    --tmpfs /tmp:rw,size=1g \
    --mount "type=bind,source=$KIT,target=/kit,readonly" \
    --mount "type=bind,source=$BASE/images,target=/images" \
    -e "ORIGINAL=$ISO" -e "OUTPUT=$OUT" \
    debian:13-slim bash -se <<'BUILDER'
set -Eeuo pipefail
umask 022
export LC_ALL=C DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1
apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update -qq
apt-get install -y --install-recommends -o APT::Install-Suggests=false ca-certificates xorriso python3 gpg gpg-agent gpgv openssl jq bash shellcheck dpkg-dev apt-utils >/dev/null
# RC9: check the signing tools before downloading the package snapshot.
echo '[GPG PREFLIGHT] Checking key generation and signature'
(
    set -Eeuo pipefail
    home=$(mktemp -d /work/gpg-preflight.XXXXXX)
    trap 'gpgconf --homedir "$home" --kill all >/dev/null 2>&1 || true; rm -rf "$home"' EXIT
    chmod 700 "$home"
    test -x /usr/bin/gpg-agent
    gpg --homedir "$home" --batch --yes --pinentry-mode loopback --passphrase '' --quick-generate-key 'Debian13-Base preflight' ed25519 sign 0
    printf '%s\n' 'RC9 signing test' > "$home/message"
    gpg --homedir "$home" --batch --yes --pinentry-mode loopback --passphrase '' --detach-sign "$home/message"
    gpg --homedir "$home" --batch --verify "$home/message.sig" "$home/message"
)
echo '[GPG PREFLIGHT] OK'
# Freeze the official stable indexes for the duration of this build.
rm -f /etc/apt/sources.list /etc/apt/sources.list.d/*.sources /etc/apt/sources.list.d/*.list
cp /kit/system/debian.sources /etc/apt/sources.list.d/debian.sources
rm -f /var/lib/apt/lists/*Release* /var/lib/apt/lists/*Packages*
apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update
mkdir -p /work/kit /work/test-tmp
cp -r /kit/. /work/kit/
chmod -R u+rwX,go-w /work/kit
find /work/kit/deb-mag/scripts -maxdepth 1 -type f -exec chmod 755 {} +
chmod 700 /work/test-tmp
TMPDIR=/work/test-tmp bash /work/kit/test-kit.sh
python3 /work/kit/build-image.py
BUILDER
