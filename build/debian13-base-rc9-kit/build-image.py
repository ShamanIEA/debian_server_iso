#!/usr/bin/env python3
"""RC9: authenticated refreshed target snapshot, guarded CD indexes, read-only UI."""
from pathlib import Path
import importlib.util, os, re, shutil, subprocess
import rc8_iso as r
import refresh_repo as repo
KIT=Path(__file__).resolve().parent
WORK=Path('/work')
source=Path('/images')/os.environ['ORIGINAL']; name=os.environ['OUTPUT']; output=WORK/name; dest=Path('/images')/name
partial=dest.with_suffix('.iso.partial')
original=WORK/'original'; verified=WORK/'verified'; stage=WORK/'stage'; payload=stage/'payload'; fresh=stage/'repo'
EXPECTED='795b77d531e8b030dabf96cb2b26c34cd8e1a6b1a404d843b2ce66300e27d176'
def run(*args,**kw): return subprocess.run([str(x) for x in args],check=True,**kw)
def sha(p): return r.file_hash(p)
def md5(p): return r.file_hash(p,'md5')
def step(s): print('\n=== '+s+' ===',flush=True)
def extract(img,folder): run('xorriso','-osirrox','on','-indev',img,'-extract','/',folder)
def paths(root,folder): return {p.relative_to(root).as_posix() for p in (root/folder).rglob('*') if p.is_file()}
def module(filename):
    spec=importlib.util.spec_from_file_location(filename,KIT/(filename+'.py')); m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
progress=module('patch-progress')

step('1/8 VERIFY PINNED RC.8 SOURCE')
assert source.name=='Debian13-Base-v1.0.0-rc.8-amd64-unattended-offline.iso'
assert name=='Debian13-Base-v1.0.0-rc.9-amd64-unattended-offline.iso'
assert not dest.exists() and not partial.exists()
checksum=Path(str(source)+'.sha256').read_text().splitlines(); assert len(checksum)==1
match=re.fullmatch(r'([0-9a-fA-F]{64}) [ *](.+)',checksum[0])
assert match and match[2].removeprefix('./')==source.name and match[1].lower()==EXPECTED
assert sha(source)==EXPECTED
extract(source,original)
assert (original/'deb-base/payload/deb-mag/VERSION').read_text().strip()=='1.0.0-rc.8'
run('md5sum','--quiet','-c','md5sum.txt',cwd=original)
assert len(repo.verify(original/r.REPO))==372
r.release(original); r.verify_indexes(original)
assert not (original/'install.amd/xen').exists()
assert not (original/'dists/trixie/InRelease').exists() and not (original/'dists/trixie/Release.gpg').exists()
assert not list((original/'dists/trixie').rglob('by-hash'))

# RC9: validate boot menu and initrd before expensive package downloads.
menu_config=WORK/'isolinux.cfg'; oldmenu=(original/'isolinux/isolinux.cfg').read_text()
assert oldmenu.count('v1.0.0-rc.8')==1
modules=re.findall(r'(?m)^UI[ \t]+(menu\.c32|vesamenu\.c32)[ \t]*$',oldmenu)
assert len(modules)==1, 'Unexpected RC8 BIOS menu module'
menu_module=modules[0]
assert (original/'isolinux'/menu_module).is_file(), f'Missing BIOS module: {menu_module}'
expected_menu=(KIT/'installer/isolinux.cfg').read_text()
assert expected_menu.count('UI menu.c32\n')==1
expected_menu=expected_menu.replace('UI menu.c32\n',f'UI {menu_module}\n',1)
actual_menu=oldmenu.replace('v1.0.0-rc.8','v1.0.0-rc.9')
if actual_menu!=expected_menu:
    import difflib
    print(''.join(difflib.unified_diff(expected_menu.splitlines(True),actual_menu.splitlines(True),fromfile='expected RC9 menu',tofile='actual RC8 menu with RC9 title')),flush=True)
    raise SystemExit('Unexpected BIOS menu difference; source ISO not modified')
menu_config.write_text(actual_menu)
assert (original/'boot/grub/grub.cfg').read_bytes()==(KIT/'installer/grub.cfg').read_bytes(), 'UEFI GRUB configuration differs'
print(f'[BOOT PREFLIGHT] BIOS: {menu_module}; UEFI: GRUB; menu configuration OK',flush=True)
patched_initrd=WORK/'initrd.gz'; progress.main(original/'install.amd/initrd.gz',patched_initrd)
print('[BOOT PREFLIGHT] Installer initrd OK',flush=True)

step('2/8 REFRESH AUTHENTICATED STABLE SNAPSHOT AND VERIFY OFFLINE DEPENDENCIES')
stage.mkdir(); current,abi=repo.make(original,fresh,WORK)

step('3/8 UPDATE NORMAL CD MAIN INDEX; PRESERVE D-I AND FIRMWARE')
removed,clones,index_updates=repo.migrate_main(original,fresh,current)
for p in (original/'dists/trixie').rglob('Contents*'):
    if not p.is_file(): continue
    if '/main/' in p.as_posix() or 'amd64' in p.name:
        # Avoid shipping silently stale optional indexes on unexpected media.
        if 'firmware' not in p.as_posix().lower():
            raw=r.CODECS[p.suffix][0](p.read_bytes()) if p.suffix in r.CODECS else p.read_bytes()
            assert not re.search(rb'linux-(image|headers|kbuild)-6\.12\.118\+',raw) or abi=='6.12.118+deb13-amd64',f'Old kernel referenced by {p}'
for dst in clones:
    assert not (original/dst).exists() or dst in removed,dst
meta=r.fields(current['linux-image-amd64'])['Version']; assert re.fullmatch(r'[0-9][0-9A-Za-z.+:~\-]*',meta),meta
old_library=(original/'deb-base/base-installer-library.sh').read_bytes()
assert old_library.count(b'linux-image-amd64=6.12.118-1')==1
new_library=old_library.replace(b'linux-image-amd64=6.12.118-1',b'linux-image-amd64='+meta.encode())
assert new_library.count(b'apt-get -s --no-install-recommends install linux-image-amd64=')==1
new_library=new_library.replace(b'apt-get -s --no-install-recommends install linux-image-amd64=',b'apt-get -s --install-recommends install linux-image-amd64=')
(stage/'base-installer-library.sh').write_bytes(new_library)
old_hook=(original/'deb-base/prepare-installer.sh').read_text()
old_hash=r.digest(old_library); assert old_hook.count(old_hash)==1
new_hook=old_hook.replace(old_hash,r.digest(new_library)).replace("RC8 CD APT hook verified","RC9 CD APT hook verified")
new_hook+='\nmkdir -p /usr/lib/finish-install.d\ncp /cdrom/deb-base/final-validation.sh /usr/lib/finish-install.d/93deb-base-final\nchmod 755 /usr/lib/finish-install.d/93deb-base-final\n'
(stage/'prepare-installer.sh').write_text(new_hook)
for p in ('base-installer-library.sh','prepare-installer.sh'): run('sh','-n',stage/p)

step('4/8 STAGE RC.9 PAYLOAD AND TTY1 PROGRESS')
shutil.copytree(original/'deb-base/payload',payload)
mag=payload/'deb-mag'; assert sha(mag/'mag_core.py')==sha(KIT/'deb-mag/mag_core.py')
shutil.copyfile(KIT/'deb-mag/VERSION',mag/'VERSION')
assert (mag/'VERSION').read_text().strip()=='1.0.0-rc.9'
for p in (mag/'scripts').iterdir(): p.chmod(0o755)
for p in (KIT/'system').iterdir():
    if p.is_file(): shutil.copyfile(p,payload/'system'/p.name)
run(mag/'scripts/deb-mag-help','--validate')
for p in ('late.sh','final-validation.sh'): shutil.copyfile(KIT/'installer'/p,stage/p)
assert sha(original/'deb-base/select-disk.sh')==sha(KIT/'installer/select-disk.sh')
old_preseed=(original/'deb-base/preseed.cfg').read_text()
assert old_preseed.count('d-i base-installer/install-recommends boolean false')==1
new_preseed=old_preseed.replace('d-i base-installer/install-recommends boolean false','d-i base-installer/install-recommends boolean true')
assert re.sub(r'(?m)^d-i passwd/root-password-crypted password .+$','d-i passwd/root-password-crypted password @ROOT_HASH@',new_preseed)==(KIT/'installer/preseed.cfg').read_text()
(stage/'preseed.cfg').write_text(new_preseed)

step('5/8 UPDATE MEDIA MANIFEST')
updates={'isolinux/isolinux.cfg':menu_config,'install.amd/initrd.gz':patched_initrd}
for p in stage.rglob('*'):
    if p.is_file(): updates['deb-base/'+p.relative_to(stage).as_posix()]=p
for key,data in index_updates.items():
    p=WORK/'index-updates'/key; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(data); updates[key]=p
lines=[]
for line in (original/'md5sum.txt').read_text().splitlines():
    match=re.fullmatch(r'([0-9a-fA-F]{32}) ([ *])(.+)',line); assert match,line
    path=match[3].removeprefix('./')
    if path in updates or path in removed or path.startswith(('deb-base/payload/','deb-base/repo/')): continue
    lines.append(line)
for path,p in sorted(updates.items()): lines.append(f'{md5(p)}  ./{path}')
for dst,src in sorted(clones.items()): lines.append(f'{md5(updates[src])}  ./{dst}')
checksums=WORK/'md5sum.txt'; checksums.write_text('\n'.join(lines)+'\n')

step('6/8 REPACK WITH ORIGINAL BIOS/UEFI METADATA')
args=['xorriso','-abort_on','FAILURE','-indev',source,'-outdev',output,'-overwrite','on','-rm_r','/deb-base/payload','/deb-base/repo','--','-rm',*['/'+p for p in sorted(removed)],'--','-map',payload,'/deb-base/payload','-map',fresh,'/deb-base/repo']
for path,p in sorted(updates.items()):
    if path.startswith(('deb-base/payload/','deb-base/repo/')): continue
    args.extend(['-map',p,'/'+path])
# Create any new parent directories explicitly before cloning files.
parents=set()
for dst in clones:
    for directory in Path(dst).parents:
        if str(directory)!='.' and not (original/directory).is_dir(): parents.add(str(directory))
for directory in sorted(parents,key=lambda p:(p.count('/'),p)):
    args.extend(['-mkdir','/'+directory,'--'])
# New package data is mapped once; ordinary CD package paths share extents.
for dst,src in sorted(clones.items()):
    args.extend(['-clone','/'+src,'/'+dst])
args.extend(['-map',checksums,'/md5sum.txt','-boot_image','any','replay','-commit','-end']);run(*args)

step('7/8 VERIFY NEW IMAGE, INDEXES, SIGNATURES AND PROTECTED COMPONENTS')
extract(output,verified);run('md5sum','--quiet','-c','md5sum.txt',cwd=verified)
assert repo.verify(verified/r.REPO)==current
r.release(verified);r.verify_indexes(verified)
for folder in ('pool','dists','firmware','install.amd','boot/grub'):
    before=paths(original,folder); after=paths(verified,folder)
    expected=(before-removed)|{p for p in clones if p.startswith(folder+'/')}
    assert after==expected,f'Unexpected file set changes: {folder}'
    for p in before-removed:
        if p in clones: continue
        assert sha(updates.get(p,original/p))==sha(verified/p),p
for p,src in clones.items(): assert sha(updates[src])==sha(verified/p),p
for p,src in updates.items(): assert sha(src)==sha(verified/p),p
assert sha(original/'install.amd/vmlinuz')==sha(verified/'install.amd/vmlinuz')
assert not (verified/'install.amd/xen').exists()
assert repo.kernel({n:r.fields(s)['Version'] for n,s in repo.cd_indexes(verified)[r.CD_INDEX].items()})==abi
assert sha(original/'deb-base/payload/deb-mag/mag_core.py')==sha(verified/'deb-base/payload/deb-mag/mag_core.py')
report=subprocess.check_output(['xorriso','-indev',str(output),'-report_el_torito','plain','-report_system_area','plain'],stderr=subprocess.STDOUT,text=True)
for mode in ('BIOS','UEFI'): assert any('El Torito boot img' in l and mode in l for l in report.splitlines()),mode
assert 'MBR isohybrid' in report and 'GPT' in report
print('D-I kernel, udeb, firmware, bootloader metadata: protected; new indexes/signatures/packages verified')

step('8/8 SAVE RC.9 TO TRUENAS')
digest=sha(output);shutil.copyfile(output,partial);assert sha(partial)==digest;partial.rename(dest)
Path(str(dest)+'.sha256').write_text(f'{digest}  {name}\n');Path(str(dest)+'.boot.txt').write_text(report)
for suffix,file in (('.packages.tsv','packages-manifest.tsv'),('.changes.tsv','version-changes.tsv'),('.snapshot.txt','snapshot-created.txt')):
    shutil.copyfile(fresh/file,Path(str(dest)+suffix))
print('========================================')
print('DEBIAN13-BASE RC.9 ISO BUILD SUCCESS')
print(f'Image: {name}\nSize: {output.stat().st_size/1024**2:.3f} MiB\nTarget kernel: {abi}\nPackages in signed snapshot: {len(current)}\nSHA256: {digest}')
print('ACTUAL BIOS/UEFI INSTALLATION, CONSOLE AND PACKAGE ACTIVATION: NOT YET TESTED')
print('========================================')
