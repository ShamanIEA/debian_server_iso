#!/usr/bin/env python3
"""RC8: shrink the pinned RC7 ISO, preserving its D-I kernel and signed repo."""
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import shlex
import subprocess
import rc8_iso as r

KIT=Path(__file__).resolve().parent
WORK=Path('/work')
source=Path('/images')/os.environ['ORIGINAL']
name=os.environ['OUTPUT']; output=WORK/name; dest=Path('/images')/name
partial=dest.with_suffix('.iso.partial')
original=WORK/'original'; verified=WORK/'verified'; stage=WORK/'stage'; payload=stage/'payload'
EXPECTED='164d482e3da945a64b928c6b2619b3d838924c6bb6ef816d37a1b90b4da2b197'


def run(*args,**kwargs):
    return subprocess.run([str(x) for x in args],check=True,**kwargs)


def sha(p): return r.file_hash(p)
def md5(p): return r.file_hash(p,'md5')
def step(s): print('\n=== '+s+' ===',flush=True)
def extract(img,folder): run('xorriso','-osirrox','on','-indev',img,'-extract','/',folder)
def paths(root,folder):
    return {p.relative_to(root).as_posix() for p in (root/folder).rglob('*') if p.is_file()}


def verify_repo(root):
    repo=root/r.REPO
    assert (repo/'.aptignr').is_file()
    assert len(list((repo/'pool').glob('*.deb')))==372
    run('gpgv','--keyring',repo/'repo-key.gpg',repo/'InRelease')
    run('gpgv','--keyring',repo/'repo-key.gpg',repo/'Release.gpg',repo/'Release')
    run('sha256sum','--quiet','-c','../SHA256SUMS',cwd=repo/'pool')
    r.release(root,key=r.REPO+'/Release')
    for record in r.paragraphs(r.raw_index(root,r.REPO+'/Packages')):
        r.verify_record(root,record,r.REPO)


step('1/8 VERIFY PINNED RC.7 SOURCE')
assert source.name=='Debian13-Base-v1.0.0-rc.7-amd64-unattended-offline.iso'
assert name=='Debian13-Base-v1.0.0-rc.8-amd64-unattended-offline.iso'
assert not dest.exists() and not partial.exists()
checksum=Path(str(source)+'.sha256').read_text().splitlines()
assert len(checksum)==1
match=re.fullmatch(r'([0-9a-fA-F]{64}) [ *](.+)',checksum[0])
assert match and match[2].removeprefix('./')==source.name and match[1].lower()==EXPECTED, 'Source checksum differs from audited RC.7'
assert sha(source)==EXPECTED, 'Source ISO checksum mismatch'
extract(source,original)
assert (original/'deb-base/payload/deb-mag/VERSION').read_text().strip()=='1.0.0-rc.7'
assert sha(original/'deb-base/payload/deb-mag/mag_core.py')=='b87e4c7f7b4e220546bf923855757f42fd17d13c2de0ed696810a05c5a2f4fd5'
run('md5sum','--quiet','-c','md5sum.txt',cwd=original)
verify_repo(original)
# The standard CD indexes in RC7 are unsigned (the separate repo is signed).
# Refuse to invalidate a signature if a different media layout is encountered.
assert not (original/'dists/trixie/InRelease').exists()
assert not (original/'dists/trixie/Release.gpg').exists()
assert not list((original/'dists/trixie').rglob('by-hash')), 'Unexpected by-hash layout'
r.release(original)
r.verify_indexes(original)

step('2/8 REPLACE TARGET KERNEL PACKAGE INDEX; KEEP D-I UDEBS')
removed,clones,index_updates=r.migrate(original)
index_updates['dists/trixie/Release']=r.release(original,index_updates)
for path in r.MICROCODE:
    assert (original/path).is_file(),path
assert (original/'install.amd/xen/initrd.gz').is_file()
assert (original/'install.amd/xen/vmlinuz').is_file()
xen_paths=paths(original,'install.amd/xen')
# Only this separately authorized Xen PV subtree is removed. No general
# Xen drivers, network/storage drivers, or ordinary BIOS/UEFI files are removed.
# Reject any optional Contents index with references that would become stale.
for p in (original/'dists/trixie').rglob('Contents*'):
    if not p.is_file(): continue
    raw=r.CODECS[p.suffix][0](p.read_bytes()) if p.suffix in r.CODECS else p.read_bytes()
    for pkg in (k for k,v in r.PAIRS.items() if k!=v):
        assert not re.search(rb'(?<![A-Za-z0-9+.-])'+re.escape(pkg.encode())+rb'(?![A-Za-z0-9+.-])',raw),f'Contents index requires separate migration: {p}'

step('3/8 STAGE RC.8 PAYLOAD AND GUARDED CD APT HOOK')
mag=payload/'deb-mag'
for directory in ('scripts','config','templates','backup','log'):
    (mag/directory).mkdir(parents=True,exist_ok=True)
for file in ('VERSION','mag_core.py','common.sh'):
    shutil.copyfile(KIT/'deb-mag'/file,mag/file)
for file in ('config.conf','menu.conf','network.json','firewall.json'):
    shutil.copyfile(KIT/'deb-mag/config'/file,mag/'config'/file)
shutil.copytree(KIT/'deb-mag/templates',mag/'templates',dirs_exist_ok=True)
commands=['deb-mag-help']+[c['name'] for group in json.loads((mag/'config/menu.conf').read_text())['groups'] for c in group['commands']]
assert len(commands)==31 and len(set(commands))==31
for command in commands:
    assert re.fullmatch(r'[a-z][a-z0-9-]{0,47}',command)
    path=mag/'scripts'/command
    shutil.copyfile(KIT/'deb-mag/scripts'/command,path); path.chmod(0o755)
for dirname in ('root','system'):
    shutil.copytree(KIT/dirname,payload/dirname)
run(mag/'scripts/deb-mag-help','--validate')
run(mag/'scripts/deb-mag-help','--list')
old_preseed=(original/'deb-base/preseed.cfg').read_text()
old_template=re.sub(r'(?m)^d-i passwd/root-password-crypted password .+$','d-i passwd/root-password-crypted password @ROOT_HASH@',old_preseed)
template=(KIT/'installer/preseed.cfg').read_text()
assert old_template.replace('string /bin/sh /cdrom/deb-base/select-disk.sh','string /bin/sh /cdrom/deb-base/prepare-installer.sh && /bin/sh /cdrom/deb-base/select-disk.sh')==template,'Unexpected preseed changes'
assert sha(original/'deb-base/select-disk.sh')==sha(KIT/'installer/select-disk.sh')
for path in ('select-disk.sh','late.sh'): shutil.copyfile(KIT/'installer'/path,stage/path)
password_hash=subprocess.check_output(['openssl','passwd','-6','-stdin'],input=os.urandom(48).hex().encode()+b'\n').decode().strip()
assert password_hash.startswith('$6$') and template.count('@ROOT_HASH@')==1
(stage/'preseed.cfg').write_text(template.replace('@ROOT_HASH@',password_hash))
r.prepare_hook(original,stage,WORK)
# Preserve the tested RC7 D-I initrd exactly (including VT remapping and gzip).
old_menu=(original/'isolinux/isolinux.cfg').read_text()
assert old_menu.count('v1.0.0-rc.7')==1
menu_config=WORK/'isolinux.cfg'; menu_config.write_text(old_menu.replace('v1.0.0-rc.7','v1.0.0-rc.8'))
assert (original/'boot/grub/grub.cfg').read_bytes()==(KIT/'installer/grub.cfg').read_bytes()
assert 'xen/' not in old_menu and 'xen/' not in (original/'boot/grub/grub.cfg').read_text()

step('4/8 BUILD UPDATED CHECKSUM MANIFEST')
updates={'isolinux/isolinux.cfg':menu_config}
for p in stage.rglob('*'):
    if p.is_file(): updates['deb-base/'+p.relative_to(stage).as_posix()]=p
for path,data in index_updates.items():
    p=WORK/'index-updates'/path; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(data); updates[path]=p
lines=[]
for line in (original/'md5sum.txt').read_text().splitlines():
    match=re.fullmatch(r'([0-9a-fA-F]{32}) ([ *])(.+)',line)
    assert match,f'Invalid checksum record: {line}'
    path=match[3].removeprefix('./')
    if path in updates or path in removed or path.startswith('install.amd/xen/') or path.startswith('deb-base/payload/'):
        continue
    lines.append(line)
for path,p in sorted(updates.items()): lines.append(f'{md5(p)}  ./{path}')
for path,src in sorted(clones.items()): lines.append(f'{md5(original/src)}  ./{path}')
checksums=WORK/'md5sum.txt'; checksums.write_text('\n'.join(lines)+'\n')

step('5/8 REPACK AND CLONE SHARED KERNEL EXTENTS')
args=['xorriso','-abort_on','FAILURE','-indev',source,'-outdev',output,'-overwrite','on',
      '-rm_r','/deb-base/payload','/install.amd/xen','--','-rm',*['/'+p for p in sorted(removed)],'--',
      '-map',payload,'/deb-base/payload',
      '-map',stage/'select-disk.sh','/deb-base/select-disk.sh',
      '-map',stage/'late.sh','/deb-base/late.sh']
for path,p in sorted(updates.items()):
    if path.startswith('deb-base/payload/') or path in ('deb-base/select-disk.sh','deb-base/late.sh'): continue
    args.extend(['-map',p,'/'+path])
for path,src in sorted(clones.items()): args.extend(['-clone','/'+src,'/'+path])
args.extend(['-map',checksums,'/md5sum.txt','-boot_image','any','replay','-commit','-end'])
run(*args)

step('6/8 VERIFY EVERY INDEX, SIGNATURE, PACKAGE AND PROTECTED FILE')
extract(output,verified)
run('md5sum','--quiet','-c','md5sum.txt',cwd=verified)
verify_repo(verified)
r.release(verified); r.verify_indexes(verified)
for folder in ('pool','dists','firmware','deb-base/repo','install.amd'):
    before=paths(original,folder); after=paths(verified,folder)
    allowed_removed=before&(removed|xen_paths)
    allowed_added={p for p in clones if p.startswith(folder+'/')}
    assert after==before-allowed_removed|allowed_added, f'Unexpected file set changes: {folder}'
    for path in before-allowed_removed:
        expected=updates.get(path,original/path)
        assert sha(expected)==sha(verified/path),f'Unexpected content change: {path}'
for path,src in clones.items(): assert sha(original/src)==sha(verified/path),path
for path,p in updates.items(): assert sha(p)==sha(verified/path),path
assert not (verified/'install.amd/xen').exists()
for p in ('install.amd/initrd.gz','install.amd/vmlinuz','boot/grub/efi.img','boot/grub/grub.cfg'):
    assert sha(original/p)==sha(verified/p),p
assert not (verified/'install.amd/gtk').exists()
# No old installed kernel package may survive anywhere (the .udebs are intentional).
for p in (verified/'pool').rglob('*.deb'):
    assert not re.match(r'linux-(image|headers|kbuild)-6\.12\.117\+',p.name),p
embedded=verified/'deb-base/payload/deb-mag'
assert (embedded/'VERSION').read_text().strip()=='1.0.0-rc.8'
assert {p.name for p in (embedded/'scripts').iterdir()}==set(commands)
assert not list((embedded/'backup').iterdir()) and not list((embedded/'log').iterdir())
report=subprocess.check_output(['xorriso','-indev',str(output),'-report_el_torito','plain','-report_system_area','plain'],stderr=subprocess.STDOUT,text=True)
for mode in ('BIOS','UEFI'):
    assert any('El Torito boot img' in line and mode in line for line in report.splitlines()),mode
assert 'MBR isohybrid' in report and 'GPT' in report
print('D-I normal kernel and initrd: byte-identical; all .udebs unchanged')
print('Signed custom repo: unchanged; CD Release and package indexes: verified')

step('7/8 VERIFY SIZE AND SHARED EXTENTS')
lba=subprocess.check_output(['xorriso','-indev',str(output),'-find','/','-type','f','-exec','report_lba','--'],stderr=subprocess.STDOUT,text=True)
extents={}
for line in lba.splitlines():
    if not line.startswith('File data lba:') or line.split(':',1)[1].strip().lower().startswith('extent'):
        continue
    m=re.fullmatch(r'File data lba:\s*(\d+)\s*,\s*(-?\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(.+)',line)
    assert m, f'Unsupported LBA record: {line}'
    parts=shlex.split(m[5]); assert len(parts)==1 and parts[0].startswith('/')
    extents.setdefault(parts[0],[]).append(tuple(int(x) for x in m.groups()[:4]))
for spans in extents.values(): spans.sort()
for path,src in clones.items():
    assert '/'+path in extents and '/'+src in extents,f'Missing LBA record for {path}'
    assert extents['/'+path]==extents['/'+src],f'Kernel package not sharing physical extents: {path}'
print('Shared CD/custom package extents: verified',len(clones))
assert output.stat().st_size < source.stat().st_size, 'Unexpected image size growth'
if output.stat().st_size >= 700*1024**2:
    print('WARNING: 700 MiB target not reached; see measured extents and actual size',flush=True)

step('8/8 SAVE RC.8 TO TRUENAS')
digest=sha(output)
shutil.copyfile(output,partial)
assert sha(partial)==digest
partial.rename(dest)
Path(str(dest)+'.sha256').write_text(f'{digest}  {name}\n')
Path(str(dest)+'.boot.txt').write_text(report)
print('========================================')
print('DEBIAN13-BASE RC.8 ISO BUILD SUCCESS')
print(f'Image: {name}')
print(f'Size: {output.stat().st_size/1024**2:.3f} MiB')
print(f'Saved: {(source.stat().st_size-output.stat().st_size)/1024**2:.3f} MiB')
print(f'SHA256: {digest}')
print('ACTUAL BIOS/UEFI INSTALLATION AND CD APT FIX: NOT YET TESTED')
print('========================================')
