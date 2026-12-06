#!/usr/bin/env bash
# Branding-only release from the accepted RC.9 ISO. No target package downloads.
set -Eeuo pipefail
BASE=${1:-/mnt/data/torrents/iso/linux/Debian13-Base}
SRC=Debian13-Base-v1.0.0-rc.9-amd64-unattended-offline.iso
OUT=Debian_13.8_Server.iso
EXPECTED=04917424c6ade130c9a1a2f5efd88c1dfea13204abe623e74130bc2c8928e968
[[ -s "$BASE/images/$SRC" ]] || { echo "Missing $BASE/images/$SRC" >&2; exit 1; }
for suffix in '' .partial .sha256 .boot.txt .pvd.txt .packages.tsv .changes.tsv .snapshot.txt; do
    [[ ! -e "$BASE/images/$OUT$suffix" ]] || { echo "Output already exists: $OUT$suffix" >&2; exit 1; }
done
printf '%s  %s\n' "$EXPECTED" "$BASE/images/$SRC" | sha256sum -c -
docker run --rm -i --name debian138-release-builder \
    --label com.centurylinklabs.watchtower.enable=false \
    --network trash --cpus 4 --log-driver none \
    --tmpfs /work:rw,exec,nosuid,nodev,size=12g \
    --tmpfs /var/lib/apt/lists:rw,size=1g \
    --tmpfs /var/cache/apt:rw,size=1g \
    --tmpfs /tmp:rw,size=1g \
    --mount "type=bind,source=$BASE/images,target=/images" \
    -e "ORIGINAL=$SRC" -e "OUTPUT=$OUT" -e "EXPECTED=$EXPECTED" \
    debian:13-slim bash -se <<'BUILDER'
set -Eeuo pipefail
umask 022
export LC_ALL=C DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1
# Only builder tools. The signed target APT repository is never regenerated.
apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update -qq
apt-get install -y --install-recommends -o APT::Install-Suggests=false xorriso python3 gpgv jq bash mawk >/dev/null

for cmd in xorriso python3 gpgv jq bash awk sha256sum md5sum; do
    command -v "$cmd" >/dev/null || exit 1
done
echo "[OK] Builder dependencies verified"

cat > /work/rebrand.py <<'PY'
import ast, gzip, hashlib, os, re, shutil, stat, subprocess
from pathlib import Path

TITLE = b'Debian 13.8 Server | v06.12.2026'
PRODUCT = b'Debian 13.8 Server'
assert len(TITLE) == 32
WORK = Path('/work')
SRC = Path('/images') / os.environ.get('ORIGINAL', 'source.iso')
DEST = Path('/images') / os.environ.get('OUTPUT', 'Debian_13.8_Server.iso')
OLD = WORK / 'original'
NEW = WORK / 'verified'
STAGE = WORK / 'branding'
ISO = WORK / DEST.name
PARTIAL = Path(str(DEST) + '.partial')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def run(*args, **kw):
    return subprocess.run([str(x) for x in args], check=True, **kw)


def hashfile(p, method='sha256'):
    with p.open('rb') as f:
        return hashlib.file_digest(f, method).hexdigest()


def step(msg):
    print('\n=== ' + msg + ' ===', flush=True)


def replace(data, before, after, count=1):
    require(data.count(before) == count, f'Unexpected count of {before!r}')
    return data.replace(before, after)


def records(raw):
    pos = 0
    while True:
        start = pos
        hdr = raw[pos:pos+110]
        require(len(hdr) == 110 and hdr[:6] in (b'070701', b'070702'), 'Expected newc/CRC cpio')
        fields = [int(hdr[i:i+8], 16) for i in range(6,110,8)]
        size, namesize = fields[6], fields[11]
        pos += 110
        require(namesize > 0 and pos+namesize <= len(raw), 'Invalid cpio name')
        name = raw[pos:pos+namesize]
        require(name.endswith(b'\0') and b'\0' not in name[:-1], 'Invalid cpio name terminator')
        path = name[:-1].removeprefix(b'./')
        pos = (pos+namesize+3)&~3
        require(pos+size <= len(raw), 'Truncated cpio entry')
        data = raw[pos:pos+size]
        pos = (pos+size+3)&~3
        require(pos <= len(raw), 'Truncated cpio padding')
        yield path, hdr, fields, name, data, raw[start:pos]
        if path == b'TRAILER!!!':
            require(not any(raw[pos:]), 'Unexpected trailing CPIO data')
            return


def cpio_replace(entry, data):
    path, hdr, fields, name, _, _ = entry
    fields = fields.copy()
    require(stat.S_ISREG(fields[1]) and fields[4] == 1, 'Expected non-hardlinked UI script')
    fields[6] = len(data)
    if hdr[:6] == b'070702':
        fields[12] = sum(data) & 0xffffffff
    out = hdr[:6] + b''.join(f'{v:08x}'.encode() for v in fields) + name
    out += b'\0' * (-len(out) % 4) + data
    return out + b'\0' * (-len(out) % 4)


def patch_initrd(blob):
    require(blob[:3] == b'\x1f\x8b\x08', 'Expected gzip initrd')
    entries = list(records(gzip.decompress(blob)))
    key = b'usr/bin/deb-base-ui.awk'
    require(sum(e[0] == key for e in entries) == 1, 'Expected one RC.9 progress renderer')
    require(any(e[0] == b'etc/inittab' and b'tty1::respawn:/usr/bin/deb-base-ui' in e[4] for e in entries), 'Unexpected TTY1')
    old = next(e[4] for e in entries if e[0] == key)
    data = replace(old, b'DEBIAN 13 BASE | v1.0.0-rc.9', TITLE)
    require(data.count(b'RC9') == 5, 'Unexpected progress markers')
    data = data.replace(b'RC9', b'RELEASE')
    run('awk', '-v', 'rows=25', '-v', 'cols=80', '-v', 'elapsed=0', '-v', 'mode=BIOS', '-f', '/dev/stdin', '/dev/null', input=data, stdout=subprocess.DEVNULL)
    out = b''.join(cpio_replace(e, data) if e[0] == key else e[5] for e in entries)
    out += b'\0' * (-len(out) % 512)
    after = list(records(out))
    require(len(entries) == len(after), 'Initrd record count changed')
    for a,b in zip(entries,after):
        require(a[0] == b[0], 'Initrd entry order changed')
        if a[0] == key:
            require(a[2][:6] == b[2][:6] and a[2][7:12] == b[2][7:12] and b[4] == data, 'UI metadata changed')
        else:
            require(a[5] == b[5], f'Protected initrd entry changed: {a[0]!r}')
    return gzip.compress(out, compresslevel=9, mtime=0)


def change_text(path, data):
    # Only the named display strings. Never run a global search-and-replace over the ISO.
    if path == 'isolinux/isolinux.cfg':
        data = replace(data, b'DEBIAN 13 BASE | v1.0.0-rc.9', TITLE)
        data = replace(data, b'Debian13-Base automatic install', b'Automatic install')
    elif path == 'boot/grub/grub.cfg':
        data = replace(data, b'Debian13-Base automatic install', TITLE + b' - automatic install')
    elif path == 'deb-base/payload/deb-mag/VERSION':
        require(data.strip() == b'1.0.0-rc.9', 'Unexpected deb-mag version')
        data = TITLE + b'\n'
    elif path == 'deb-base/payload/system/firstboot.sh':
        data = replace(data, b'DEBIAN 13 BASE | v1.0.0-rc.9', TITLE)
    elif path == 'deb-base/payload/system/configure.sh':
        data = replace(data, b'Debian13-Base v1.0.0-rc.9', TITLE)
        data = replace(data, b'RC9 VALIDATION', b'RELEASE VALIDATION', 2)
    elif path == 'deb-base/late.sh':
        data = replace(data, b'configuring Debian13-Base', b'configuring ' + TITLE)
        data = replace(data, b'RC9 target configuration failed', b'RELEASE target configuration failed')
    elif path == 'deb-base/final-validation.sh':
        require(data.count(b'RC9') == 3, 'Unexpected finish-install markers')
        data = data.replace(b'RC9', b'RELEASE')
    elif path == 'deb-base/prepare-installer.sh':
        data = replace(data, b'RC8 CD fix', b'CD fix')
        data = replace(data, b'RC9 CD APT hook verified', b'RELEASE CD APT hook verified')
    elif path == 'deb-base/payload/deb-mag/mag_core.py':
        data = replace(data, b'use Debian13-Base provisioner.', b'use Debian 13.8 Server provisioner.')
        ast.parse(data)
    else:
        raise ValueError(path)
    return data

TEXTS = (
    'isolinux/isolinux.cfg', 'boot/grub/grub.cfg',
    'deb-base/payload/deb-mag/VERSION', 'deb-base/payload/system/firstboot.sh',
    'deb-base/payload/system/configure.sh', 'deb-base/late.sh',
    'deb-base/final-validation.sh', 'deb-base/prepare-installer.sh',
    'deb-base/payload/deb-mag/mag_core.py',
)


def read_pvd(path):
    with path.open('rb') as f:
        f.seek(16*2048)
        for _ in range(128):
            data = f.read(2048)
            require(len(data) == 2048 and data[1:6] == b'CD001', 'Invalid volume descriptor')
            if data[0] == 1:
                return data
            if data[0] == 255:
                break
    raise ValueError('Primary Volume Descriptor not found')


def bootreport(img):
    return run('xorriso','-indev',img,'-report_el_torito','plain','-report_system_area','plain','-pvd_info', stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout


def bootcheck(report):
    for mode in ('BIOS', 'UEFI'):
        require(any('El Torito boot img' in l and mode in l for l in report.splitlines()), 'Missing '+mode+' boot')
    require('MBR isohybrid' in report and 'GPT' in report, 'Hybrid MBR/GPT boot equipment missing')


def extract(img, folder):
    run('xorriso','-osirrox','on','-indev',img,'-extract','/',folder)


def inventory(folder):
    result = {}
    for p in folder.rglob('*'):
        path = p.relative_to(folder).as_posix()
        if p.is_symlink(): result[path] = ('symlink', os.readlink(p))
        elif p.is_file(): result[path] = ('file', hashfile(p))
        elif p.is_dir(): result[path] = ('directory', '')
        else: raise ValueError('Unexpected ISO object: '+path)
    return result


def main():
    step('1/5 VERIFY ACCEPTED RC.9 IMAGE')
    require(hashfile(SRC) == os.environ['EXPECTED'], 'Source SHA256 mismatch')
    require(not DEST.exists() and not PARTIAL.exists(), 'Refusing to overwrite an existing ISO')
    original_report = bootreport(SRC); bootcheck(original_report)
    extract(SRC, OLD)
    run('md5sum','--quiet','-c','md5sum.txt',cwd=OLD)
    repo = OLD/'deb-base/repo'
    require(len(list((repo/'pool').glob('*.deb'))) == 683, 'Expected 683 DEBs')
    for args in (('InRelease',),('Release.gpg','Release')):
        run('gpgv','--keyring',repo/'repo-key.gpg',*(repo/a for a in args))
    run('sha256sum','--quiet','-c',repo/'SHA256SUMS',cwd=repo/'pool')
    before = inventory(OLD)
    step('2/5 CHANGE BRANDING AND REBUILD ONLY THE UI RECORD')
    updates = {}
    for path in TEXTS + ('install.amd/initrd.gz',):
        old = OLD/path
        require(old.is_file() and not old.is_symlink(), 'Missing file '+path)
        dest = STAGE/path; dest.parent.mkdir(parents=True,exist_ok=True)
        data = patch_initrd(old.read_bytes()) if path.endswith('/initrd.gz') else change_text(path,old.read_bytes())
        dest.write_bytes(data); dest.chmod(stat.S_IMODE(old.stat().st_mode)); updates[path] = dest
        if path.endswith('.sh'):
            shebang = data.splitlines()[0]
            shell = 'bash' if b'bash' in shebang else 'sh'
            run(shell, '-n', dest)
        print('BRANDING:',path,flush=True)
    # Test the original menu validation and new version from a temporary payload.
    mag = WORK/'mag-test'; shutil.copytree(OLD/'deb-base/payload/deb-mag',mag)
    for path in ('VERSION','mag_core.py'):
        shutil.copyfile(updates['deb-base/payload/deb-mag/'+path],mag/path)
    run('bash',mag/'scripts/deb-mag-help','--validate')
    require(run('bash',mag/'scripts/deb-mag-help','--version',stdout=subprocess.PIPE).stdout.strip() == TITLE, 'Unexpected management version')
    checksums = STAGE/'md5sum.txt'; lines=[]; seen=set()
    for line in (OLD/'md5sum.txt').read_text().splitlines():
        m = re.fullmatch(r'([0-9a-fA-F]{32}) ([ *])(.+)',line)
        require(m is not None, 'Unrecognised media checksum entry')
        path=m[3].removeprefix('./')
        if path in updates:
            require(path not in seen,'Duplicate checksum path '+path)
            lines.append(f'{hashfile(updates[path],"md5")}  ./{path}');seen.add(path)
        else: lines.append(line)
    for path in sorted(updates.keys()-seen):
        lines.append(f'{hashfile(updates[path],"md5")}  ./{path}')
    checksums.write_text('\n'.join(lines)+'\n'); updates['md5sum.txt']=checksums
    step('3/5 REPACK WITH BIOS/UEFI AND ISO VOLUME METADATA')
    args=['xorriso','-abort_on','FAILURE','-indev',SRC,'-outdev',ISO,'-overwrite','on']
    for path,p in sorted(updates.items()): args.extend(['-map',p,'/'+path])
    args.extend(['-boot_image','any','replay','-volid',TITLE.decode(),'-volset_id',TITLE.decode(),'-application_id',TITLE.decode().upper().replace('|','-'),'-commit','-end'])
    run(*args)
    step('4/5 VERIFY NEW IMAGE AND PROTECTED FILES')
    pvd=read_pvd(ISO)
    require(pvd[40:72]==TITLE,'ISO Primary Volume ID is not the requested exact text')
    require(pvd[190:318].rstrip(b' ')==TITLE,'Volume Set ID mismatch')
    require(pvd[574:702].rstrip(b' ')==TITLE.upper().replace(b'|',b'-'),'Application ID mismatch')
    report=bootreport(ISO); bootcheck(report)
    extract(ISO,NEW)
    run('md5sum','--quiet','-c','md5sum.txt',cwd=NEW)
    after=inventory(NEW)
    require(before.keys()==after.keys(),'ISO file tree changed unexpectedly')
    # xorriso can regenerate the El Torito catalog and refresh the BIOS boot info table.
    cat_paths=set()
    for line in original_report.splitlines():
        m=re.match(r'El Torito cat path\s*:\s*/(.*)$',line)
        if m: cat_paths.add(m[1].strip())
    for path in before:
        if path in updates:
            require(after[path]==('file',hashfile(updates[path])), 'Updated file mismatch: '+path)
        elif before[path]!=after[path]:
            if path in cat_paths:
                print('Boot catalog regenerated:',path)
            elif path=='isolinux/isolinux.bin':
                a=(OLD/path).read_bytes(); b=(NEW/path).read_bytes()
                require(a[:8]==b[:8] and a[64:]==b[64:] and len(a)==len(b),'BIOS boot image changed beyond boot info table')
                print('BIOS boot info table refreshed:',path)
            else: raise ValueError('Protected file changed: '+path)
    repo2=NEW/'deb-base/repo'
    for args in (('InRelease',),('Release.gpg','Release')):
        run('gpgv','--keyring',repo2/'repo-key.gpg',*(repo2/a for a in args))
    run('sha256sum','--quiet','-c',repo2/'SHA256SUMS',cwd=repo2/'pool')
    print('All 683 DEBs, signed repository, D-I kernel, udeb, firmware, preseed and package indexes unchanged.')
    step('5/5 SAVE RELEASE TO TRUENAS')
    digest=hashfile(ISO)
    require(not DEST.exists() and not PARTIAL.exists(),'Output appeared during build')
    # Save the new image separately; never modify the accepted source ISO.
    shutil.copyfile(ISO,PARTIAL)
    require(hashfile(PARTIAL)==digest,'TrueNAS copy SHA256 mismatch')
    PARTIAL.rename(DEST)
    Path(str(DEST)+'.sha256').write_text(f'{digest}  {DEST.name}\n')
    Path(str(DEST)+'.boot.txt').write_text(report)
    Path(str(DEST)+'.pvd.txt').write_text(run('xorriso','-indev',ISO,'-pvd_info',stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True).stdout)
    for suffix,name in (('.packages.tsv','packages-manifest.tsv'),('.changes.tsv','version-changes.tsv'),('.snapshot.txt','snapshot-created.txt')):
        shutil.copyfile(repo2/name,Path(str(DEST)+suffix))
    print('========================================')
    print(TITLE.decode())
    print(f'Image: {DEST.name}\nSize: {DEST.stat().st_size/1024**2:.3f} MiB\nSHA256: {digest}')
    print('RELEASE REPACK SUCCESS. BIOS/UEFI metadata verified; real boot of renamed ISO not yet tested.')
    print('========================================')

if __name__=='__main__': main()
PY
python3 /work/rebrand.py
BUILDER
