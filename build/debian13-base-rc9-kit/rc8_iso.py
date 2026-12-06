#!/usr/bin/env python3
"""RC8 CD-index migration. Never modify the source ISO or signed repository.
All inputs are checked against the pinned source image and its manifests.
"""
from pathlib import Path, PurePosixPath
import bz2
import gzip
import hashlib
import lzma
import re
import subprocess

OLD = '6.12.117'
NEW = '6.12.118'
OLD_VERSION = OLD+'-1'
NEW_VERSION = NEW+'-1'
CD_INDEX = 'dists/trixie/main/binary-amd64/Packages'
REPO = 'deb-base/repo'
PAIRS = {
    f'linux-image-{OLD}+deb13-amd64': f'linux-image-{NEW}+deb13-amd64',
    'linux-image-amd64': 'linux-image-amd64',
    f'linux-headers-{OLD}+deb13-amd64': f'linux-headers-{NEW}+deb13-amd64',
    f'linux-headers-{OLD}+deb13-common': f'linux-headers-{NEW}+deb13-common',
    'linux-headers-amd64': 'linux-headers-amd64',
}
KBUILD_OLD = f'linux-kbuild-{OLD}+deb13'
KBUILD_NEW = f'linux-kbuild-{NEW}+deb13'
MICROCODE = (
    'pool/non-free-firmware/i/intel-microcode/intel-microcode_3.20260925.1~deb13u1_amd64.deb',
    'pool/non-free-firmware/a/amd64-microcode/amd64-microcode_3.20250311.1_amd64.deb',
    'pool/main/i/iucode-tool/iucode-tool_2.3.1-3_amd64.deb',
)
CODECS = {'.gz': (gzip.decompress, lambda b:gzip.compress(b,compresslevel=9,mtime=0)),
          '.xz': (lzma.decompress, lambda b:lzma.compress(b,preset=6)),
          '.bz2': (bz2.decompress, lambda b:bz2.compress(b,compresslevel=9))}
ALGOS = {'MD5Sum':'md5','SHA1':'sha1','SHA256':'sha256','SHA512':'sha512'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def safe_path(value):
    p=PurePosixPath(value.removeprefix('./'))
    require(not p.is_absolute() and p.parts and '..' not in p.parts and '\n' not in value, f'Unsafe path: {value!r}')
    return p.as_posix()


def digest(data, algo='sha256'):
    return hashlib.new(algo,data).hexdigest()


def file_hash(path,algo='sha256'):
    with path.open('rb') as f:
        return hashlib.file_digest(f,algo).hexdigest()


def paragraphs(raw):
    return [s for s in re.split(rb'\n[ \t]*\n',raw.strip()) if s.strip()]


def fields(stanza):
    return {k.decode():v.decode('utf-8','surrogateescape') for k,v in re.findall(rb'^([A-Za-z0-9-]+):[ \t]*(.*)$',stanza,re.M)}


def replace_field(stanza,key,value):
    s,n=re.subn(rb'^'+key.encode()+rb':[^\n]*$',lambda _:key.encode()+b': '+value.encode(),stanza,flags=re.M)
    require(n==1,f'Missing or duplicate {key} in {fields(stanza).get("Package")}')
    return s


def raw_index(root,base,updates=None):
    updates=updates or {}
    values=[]
    for suffix in ('',*CODECS):
        p=base+suffix
        if p in updates: data=updates[p]
        elif (root/p).is_file(): data=(root/p).read_bytes()
        else: continue
        values.append(CODECS[suffix][0](data) if suffix else data)
    require(values,f'No index: {base}')
    require(all(v==values[0] for v in values),'Index encodings differ: '+base)
    return values[0]


def verify_record(root,stanza,prefix=''):
    f=fields(stanza)
    require(all(x in f for x in ('Package','Version','Filename','Size','SHA256')),f'Incomplete package record: {f.get("Package")}')
    path=safe_path(f['Filename'])
    p=root/prefix/path
    require(p.is_file(),f'Missing package: {p}')
    require(p.stat().st_size==int(f['Size']),f'Package size mismatch: {p}')
    require(file_hash(p)==f['SHA256'],f'Package SHA256 mismatch: {p}')
    return safe_path((PurePosixPath(prefix)/path).as_posix())


def one(records,name,version):
    matched=[s for s in records if fields(s).get('Package')==name and fields(s).get('Version')==version]
    require(len(matched)==1,f'Expected one {name} {version}, found {len(matched)}')
    return matched[0]


def migrate(root):
    """Return exact paths to remove, source->destination clones, index updates.
    Only selected regular .deb paths are removed; .udebs are untouched.
    """
    root=Path(root)
    cd=paragraphs(raw_index(root,CD_INDEX))
    repo=paragraphs(raw_index(root,REPO+'/Packages'))
    pairs=dict(PAIRS)
    if any(fields(s).get('Package')==KBUILD_OLD for s in cd):
        pairs[KBUILD_OLD]=KBUILD_NEW
    mapping={}; removed=set(); clones={}
    for old,new in pairs.items():
        before=one(cd,old,OLD_VERSION); after=one(repo,new,NEW_VERSION)
        src=verify_record(root,after,REPO)
        dst_old=verify_record(root,before)
        require(dst_old.startswith('pool/main/l/') and dst_old.endswith('.deb'),f'Unexpected old path: {dst_old}')
        require(src.startswith(REPO+'/pool/') and src.endswith('.deb'),f'Unexpected new path: {src}')
        dst=(PurePosixPath(dst_old).parent/PurePosixPath(src).name).as_posix()
        require(not (root/dst).exists(),f'New destination already exists: {dst}')
        require(fields(before)['Architecture']==fields(after)['Architecture'],f'Architecture changed: {old}')
        mapping[before]=replace_field(after,'Filename',dst)
        removed.add(dst_old); clones[dst]=src
        print(f'REPLACE {old} -> {new}: {dst_old} => {dst}',flush=True)
    # Ensure the updated CD headers have their matching kbuild available.
    # It is already present in the signed repo; use a shared extent on CD.
    if KBUILD_OLD not in pairs and not any(fields(s).get('Package')==KBUILD_NEW for s in cd):
        after=one(repo,KBUILD_NEW,NEW_VERSION)
        src=verify_record(root,after,REPO)
        dst='pool/main/l/linux/'+PurePosixPath(src).name
        require((root/PurePosixPath(dst).parent).is_dir() and not (root/dst).exists(),f'Unexpected kbuild destination: {dst}')
        clones[dst]=src
        cd.append(replace_field(after,'Filename',dst))
    new_cd=[mapping.get(s,s) for s in cd]
    # Old versioned packages must not be referenced by remaining normal CD packages.
    old_names=[k for k in pairs if k!=pairs[k]]
    for s in new_cd:
        f=fields(s)
        require(f.get('Package') not in old_names,f'Old kernel record retained: {f.get("Package")}')
        for field in ('Depends','Pre-Depends','Recommends'):
            for k in old_names:
                require(not re.search(r'(?<![A-Za-z0-9+.-])'+re.escape(k)+r'(?![A-Za-z0-9+.-])',f.get(field,'')),f'{f.get("Package")} still requires {k}')
    raw=b'\n\n'.join(new_cd)+b'\n\n'
    updates={}
    for suffix in ('',*CODECS):
        key=CD_INDEX+suffix
        if (root/key).is_file():
            updates[key]=CODECS[suffix][1](raw) if suffix else raw
    require(updates,'No output index format')
    return removed,clones,updates


def release_data(root,relpath,updates):
    p=relpath
    if p in updates: return updates[p]
    if (root/p).is_file(): return (root/p).read_bytes()
    # The official CD Release includes hashes of uncompressed Packages even
    # when only Packages.gz is physically stored on the medium.
    if PurePosixPath(p).name=='Packages':
        return raw_index(root,p,updates)
    raise ValueError('Missing Release entry: '+p)


def release(root,updates=None,key='dists/trixie/Release'):
    """Verify every original Release checksum; regenerate changed entries."""
    root=Path(root); updates=updates or {}
    base=PurePosixPath(key).parent.as_posix()+'/'
    lines=(root/key).read_text().splitlines(); section=None; out=[]; count=0; raw_count=0; changed=0
    for line in lines:
        if line and not line[0].isspace():
            section=ALGOS.get(line.split(':',1)[0]) if line.endswith(':') else None
        if section and line.startswith((' ','\t')):
            parts=line.split(); require(len(parts)==3,f'Invalid Release checksum record: {line}')
            expected,size,rel=parts; p=base+safe_path(rel)
            before=release_data(root,p,{})
            require(len(before)==int(size) and digest(before,section)==expected.lower(),f'Release {section} mismatch: {p}')
            count+=1
            if not (root/p).exists(): raw_count+=1
            after=release_data(root,p,updates)
            if before!=after:
                line=f' {digest(after,section)} {len(after):16d} {rel}'
                changed+=1
        out.append(line)
    require(count>0,'No Release hash records')
    print(f'Release verification: {count} hashes OK; {raw_count} virtual uncompressed hashes; {changed} updated',flush=True)
    return ('\n'.join(out)+'\n').encode()


def verify_indexes(root):
    """Validate file size/SHA256 for every indexed .deb and .udeb on CD."""
    root=Path(root)
    bases=set()
    for p in (root/'dists/trixie').rglob('Packages*'):
        if p.is_file() and (p.name=='Packages' or p.name in ['Packages'+s for s in CODECS]):
            bases.add(p.relative_to(root).as_posix().removesuffix(p.suffix) if p.suffix in CODECS else p.relative_to(root).as_posix())
    require(CD_INDEX in bases,'Missing main package index')
    count=0
    for base in sorted(bases):
        for record in paragraphs(raw_index(root,base)):
            verify_record(root,record); count+=1
    print(f'CD package records verified: {count}',flush=True)
    return count


# Patch exactly one known upstream function, not the .udeb itself.
# apt-cdrom add scans the medium and populates the indexes; apt-get update
# tries to fetch CD Release via the cdrom acquisition method instead.
APT_OLD = re.compile(r'^apt_update \(\) \{\n\s*log-output -t base-installer chroot /target apt-get update \\\n\s*\|\| apt_update_failed=\$\?\n\s*\n\s*if \[ "\$apt_update_failed" \]; then\n\s*warning "apt update failed: \$apt_update_failed"\n\s*fi\n\}',re.M)
APT_BRANCH='''apt_update () {
    if [ "$PROTOCOL" = file ]; then
        info "DEB-BASE: refresh CD indexes using apt-cdrom"
        if ! log-output -t base-installer chroot /target apt-cdrom add </dev/null; then
            error "DEB-BASE: apt-cdrom refresh failed"
            exit 1
        fi
        if ! log-output -t base-installer chroot /target apt-get -s --no-install-recommends install linux-image-amd64=6.12.118-1; then
            error "DEB-BASE: offline target kernel dependency check failed"
            exit 1
        fi
        return 0
    fi
'''


def patch_library(data):
    text=data.decode('utf-8')
    require('configure_apt ()' in text and 'chroot /target apt-cdrom add </dev/null' in text,'Unexpected base-installer CD setup')
    matches=list(APT_OLD.finditer(text))
    require(len(matches)==1,'Unknown apt_update implementation; no patch applied')
    m=matches[0]
    original=m.group(0)
    replacement=APT_BRANCH+original.split('\n',1)[1]
    return (text[:m.start()]+replacement+text[m.end():]).encode()


def prepare_hook(original,stage,work):
    pkg=original/'pool/main/b/base-installer/base-installer_1.226_all.udeb'
    require(pkg.is_file(),'Expected base-installer 1.226 udeb')
    temp=work/'base-installer'; temp.mkdir()
    subprocess.run(['dpkg-deb','-x',str(pkg),str(temp)],check=True)
    lib=temp/'usr/lib/base-installer/library.sh'
    require(lib.is_file(),'base-installer library not found')
    before=lib.read_bytes(); after=patch_library(before)
    (stage/'base-installer-library.sh').write_bytes(after)
    subprocess.run(['sh','-n',str(stage/'base-installer-library.sh')],check=True)
    hook=f'''#!/bin/sh
set -eu
lib=/usr/lib/base-installer/library.sh
new=/cdrom/deb-base/base-installer-library.sh
expected={digest(before)}
patched={digest(after)}
actual=$(sha256sum "$lib")
actual=${{actual%% *}}
if [ "$actual" = "$expected" ]; then
    printf '%s  %s\\n' "$patched" "$new" | sha256sum -c -
    cp "$new" "$lib"
elif [ "$actual" != "$patched" ]; then
    logger -t deb-base 'ERROR: unexpected base-installer library; cannot apply RC8 CD fix'
    exit 1
fi
printf '%s  %s\\n' "$patched" "$lib" | sha256sum -c -
logger -t deb-base 'RC8 CD APT hook verified'
'''
    (stage/'prepare-installer.sh').write_text(hook)
    subprocess.run(['sh','-n',str(stage/'prepare-installer.sh')],check=True)
