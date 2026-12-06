#!/usr/bin/env python3
"""RC9: authenticated stable package snapshot; no changes to builder's installed packages.
Run in disposable amd64 Debian 13 builder. D-I assets are separate from target packages.
"""
from pathlib import Path, PurePosixPath
import gzip, os, re, shutil, subprocess
from datetime import datetime, timezone
import rc8_iso as r
ROOT=Path(__file__).resolve().parent
NEW={'apt-listchanges','cloud-guest-utils','fail2ban','fd-find','gdisk','gnupg','httpie','iotop-c','nethogs','parted','ripgrep','udev','unattended-upgrades','wireguard-tools','yq'}
MICRO={'intel-microcode','amd64-microcode','iucode-tool'}
VERSIONED=re.compile(r'^linux-(?:image|headers|kbuild)-[0-9]')
NAME=re.compile(r'^[a-z0-9][a-z0-9+.-]*$')
MIRRORS='''deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://deb.debian.org/debian trixie main contrib non-free non-free-firmware
deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://deb.debian.org/debian trixie-updates main contrib non-free non-free-firmware
deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://security.debian.org/debian-security trixie-security main contrib non-free non-free-firmware
'''

def run(*args,**kw): return subprocess.run([str(x) for x in args],check=True,**kw)
def output(*args,**kw): return subprocess.check_output([str(x) for x in args],text=True,**kw)
def records(root,base): return r.paragraphs(r.raw_index(root,base))
def by_name(stanzas):
    out={}
    for stanza in stanzas:
        f=r.fields(stanza); n=f['Package']; assert NAME.fullmatch(n),n
        assert f['Architecture'] in ('amd64','all'),f
        assert n not in out,f'Duplicate package: {n}'
        out[n]=stanza
    return out

def verify(repo):
    for args in (('InRelease',),('Release.gpg','Release')):
        run('gpgv','--keyring',repo/'repo-key.gpg',*(repo/a for a in args))
    r.release(repo,key='Release'); pkgs=by_name(records(repo,'Packages'))
    files=set()
    for s in pkgs.values(): files.add(r.verify_record(repo,s))
    assert files=={p.relative_to(repo).as_posix() for p in (repo/'pool').glob('*.deb')},'Unexpected unindexed DEB'
    return pkgs

def apt_env(base,source):
    base.mkdir(); (base/'lists/partial').mkdir(parents=True); (base/'archives/partial').mkdir(parents=True)
    (base/'sources.list').write_text(source); (base/'status').touch(); (base/'preferences').touch()
    (base/'empty-sourceparts').mkdir(); (base/'empty-preferencesparts').mkdir()
    opts=['-o',f'Dir::Etc::sourcelist={base}/sources.list','-o',f'Dir::Etc::sourceparts={base}/empty-sourceparts','-o',f'Dir::Etc::preferences={base}/preferences','-o',f'Dir::Etc::preferencesparts={base}/empty-preferencesparts','-o',f'Dir::State::status={base}/status','-o',f'Dir::State::lists={base}/lists','-o',f'Dir::Cache::archives={base}/archives','-o','Dir::Cache::pkgcache=','-o','Dir::Cache::srcpkgcache=','-o','APT::Architecture=amd64','-o','APT::Install-Recommends=true','-o','APT::Install-Suggests=false','-o','Acquire::Retries=3','-o','APT::Update::Error-Mode=any']
    run('apt-get',*opts,'update')
    return opts

def plan(opts,requested):
    txt=output('apt-get',*opts,'-s','--install-recommends','--no-remove','install',*sorted(requested))
    result={}
    for line in txt.splitlines():
        if line.startswith('Inst '):
            m=re.match(r'^Inst ([a-z0-9+.-]+)(?::amd64)? (?:\[[^]]+\] )?\((\S+) ',line)
            assert m,line
            assert m[1] not in result,line
            result[m[1]]=m[2]
    assert set(requested)<=set(result),f'Missing requested packages: {set(requested)-set(result)}'
    return result

def kernel(plan):
    images=[n for n in plan if re.match(r'^linux-image-[0-9]',n)]
    assert len(images)==1 and images[0].endswith('-amd64'),images
    abi=images[0].removeprefix('linux-image-')
    assert re.fullmatch(r'6\.12\.[0-9]+\+deb13(?:\.[0-9]+)?-amd64',abi),f'Unexpected stable kernel ABI {abi}; review before build'
    header='linux-headers-'+abi
    assert header in plan and plan[header]==plan[images[0]],'Kernel/headers version mismatch'
    assert 'linux-image-amd64' in plan and 'linux-headers-amd64' in plan
    return abi

def cd_indexes(root):
    bases=set()
    for p in (root/'dists/trixie').rglob('Packages*'):
        if p.parent.name!='binary-amd64' or '/debian-installer/' in p.as_posix(): continue
        if p.name=='Packages' or p.name in ['Packages'+s for s in r.CODECS]:
            bases.add(p.relative_to(root).as_posix().removesuffix(p.suffix) if p.suffix in r.CODECS else p.relative_to(root).as_posix())
    assert r.CD_INDEX in bases
    return {base:by_name(records(root,base)) for base in sorted(bases)}

def make(original,repo,work):
    assert output('dpkg','--print-architecture').strip()=='amd64'
    before=verify(original/r.REPO); assert len(before)==372
    requested=(ROOT/'system/requested-packages.txt').read_text().splitlines(); oldreq=(original/r.REPO/'requested-packages.txt').read_text().splitlines()
    assert len(requested)==len(set(requested))==105 and len(oldreq)==90 and set(requested)==set(oldreq)|NEW and not set(oldreq)&NEW
    cds=cd_indexes(original); main=cds[r.CD_INDEX]
    # Include the target baseline and both bootloader families. The firmware
    # index of the installer itself is retained as a hardware-detection asset.
    base={n for n,s in main.items() if r.fields(s).get('Priority') in ('required','important') or r.fields(s).get('Essential')=='yes'}
    base={n for n in base if not VERSIONED.match(n)}
    common=set(requested)|base
    scenarios=[common|boot|vendor for boot in ({'grub-pc'},{'grub-efi-amd64','shim-signed'}) for vendor in ({'intel-microcode','iucode-tool'},{'amd64-microcode'})]
    opts=apt_env(work/'resolver',MIRRORS)
    plans=[]
    labels=('BIOS / Intel','BIOS / AMD','UEFI / Intel','UEFI / AMD')
    print('[APT POLICY] Depends + Pre-Depends + Recommends; no Suggests',flush=True)
    for i,scenario in enumerate(scenarios):
        print(f'[APT ONLINE {i+1}/4] Resolving {labels[i]} ({len(scenario)} requested packages)...',flush=True)
        plans.append(plan(opts,scenario))
        print(f'[APT ONLINE {i+1}/4] OK: {len(plans[-1])} resolved packages',flush=True)
    abis={kernel(p) for p in plans}; assert len(abis)==1,abis; abi=abis.pop()
    chosen={}
    for p in plans:
        for n,v in p.items():
            assert n not in chosen or chosen[n]==v,f'BIOS/UEFI or vendor dependency version conflict: {n}'
            chosen[n]=v
    # Refresh also the names previously included in the repository and every
    # normal CD package. Do not retain obsolete version-specific kernels.
    all_names=set(before)|set().union(*(set(d) for d in cds.values()))|set(requested)|MICRO
    direct=sorted(n for n in all_names if not VERSIONED.match(n) and n not in chosen)
    repo.mkdir(); pool=repo/'pool'; pool.mkdir(mode=0o755); (repo/'.aptignr').touch()
    download=work/'downloads'; download.mkdir(mode=0o755); shutil.chown(download, user='_apt')
    names=[f'{n}={v}' for n,v in sorted(chosen.items())]+direct
    for i in range(0,len(names),40):
        print(f'[APT DOWNLOAD] {i+1}-{min(i+40,len(names))}/{len(names)} packages',flush=True)
        run('apt-get',*opts,'download',*names[i:i+40],cwd=download)
    found={}
    for p in sorted(download.glob('*.deb')):
        n=output('dpkg-deb','-f',p,'Package').strip(); v=output('dpkg-deb','-f',p,'Version').strip()
        assert NAME.fullmatch(n) and n not in found,(n,v)
        assert n not in chosen or chosen[n]==v,(n,v,chosen.get(n))
        assert n in chosen or n in direct,n
        arch=output('dpkg-deb','-f',p,'Architecture').strip(); assert arch in ('amd64','all'),arch
        version_without_epoch=v.split(':',1)[-1]; assert re.fullmatch(r'[0-9A-Za-z.+~\-]+',version_without_epoch),v
        filename=f'{n}_{version_without_epoch}_{arch}.deb'
        assert not (pool/filename).exists(),filename
        found[n]=v; shutil.move(p,pool/filename)
    assert set(found)==set(chosen)|set(direct),f'Missing downloads: {(set(chosen)|set(direct))-set(found)}'
    assert kernel(found)==abi
    raw=subprocess.check_output(['apt-ftparchive','packages','pool'],cwd=repo)
    (repo/'Packages').write_bytes(raw); (repo/'Packages.gz').write_bytes(gzip.compress(raw,compresslevel=9,mtime=0))
    (repo/'Release').write_bytes(subprocess.check_output(['apt-ftparchive','-o','APT::FTPArchive::Release::Origin=Debian13-Base RC9 Offline','-o','APT::FTPArchive::Release::Label=Debian13-Base RC9 Offline','release','.'],cwd=repo))
    home=work/'gpg'; home.mkdir(mode=0o700)
    gpg=['gpg','--homedir',str(home),'--batch','--yes','--pinentry-mode','loopback','--passphrase','']
    try:
        run(*gpg,'--quick-generate-key','Debian13-Base RC9 Offline Snapshot','ed25519','sign','0')
        run(*gpg,'--output',repo/'repo-key.gpg','--export')
        run(*gpg,'--output',repo/'InRelease','--clearsign',repo/'Release')
        run(*gpg,'--output',repo/'Release.gpg','--detach-sign',repo/'Release')
    finally:
        run('gpgconf','--homedir',home,'--kill','all'); shutil.rmtree(home)
    current=verify(repo); assert {n:r.fields(s)['Version'] for n,s in current.items()}==found
    offline=apt_env(work/'offline',f'deb [signed-by={repo}/repo-key.gpg] file:{repo} ./\n')
    for i,(scenario,online) in enumerate(zip(scenarios,plans)):
        print(f'[APT OFFLINE {i+1}/4] Resolving {labels[i]}...',flush=True)
        resolved=plan(offline,scenario)
        assert kernel(resolved)==abi
        assert resolved==online,'Offline-only resolution differs from signed online plan'
        print(f'[APT OFFLINE {i+1}/4] OK: {len(resolved)} resolved packages',flush=True)
    # Exercise actual local-only APT acquisition as well as simulations. Source
    # URLs in this APT instance are exclusively file:; no mirror fallback.
    checkdir=work/'offline-download-check'; checkdir.mkdir(mode=0o755); shutil.chown(checkdir, user='_apt')
    exact=[f'{n}={v}' for n,v in sorted(found.items())]
    for i in range(0,len(exact),40):
        print(f'[APT OFFLINE ACQUIRE] {i+1}-{min(i+40,len(exact))}/{len(exact)} packages',flush=True)
        run('apt-get',*offline,'download',*exact[i:i+40],cwd=checkdir)
    seen=set()
    for p in checkdir.glob('*.deb'):
        n=output('dpkg-deb','-f',p,'Package').strip()
        assert n in current and n not in seen,n
        assert r.file_hash(p)==r.fields(current[n])['SHA256'],f'Offline acquisition hash mismatch: {n}'
        seen.add(n)
    assert seen==set(found),'Offline acquisition did not fetch every DEB'
    shutil.rmtree(checkdir)
    (repo/'snapshot-created.txt').write_text(datetime.now(timezone.utc).isoformat()+'\n')
    (repo/'requested-packages.txt').write_text('\n'.join(requested)+'\n')
    (repo/'kernel-abi.txt').write_text(abi+'\n')
    (repo/'packages-manifest.tsv').write_text(''.join(f'{n}\t{found[n]}\n' for n in sorted(found)))
    (repo/'SHA256SUMS').write_text(''.join(f'{r.file_hash(p)}  {p.name}\n' for p in sorted(pool.glob('*.deb'))))
    versions={n:r.fields(s)['Version'] for d in cds.values() for n,s in d.items()}; versions.update({n:r.fields(s)['Version'] for n,s in before.items()})
    (repo/'version-changes.tsv').write_text('Package\tRC8\tRC9\n'+''.join(f'{n}\t{versions.get(n,"-")}\t{found.get(n,"-")}\n' for n in sorted(set(versions)|set(found)) if versions.get(n)!=found.get(n)))
    print(f'RC9 snapshot: {len(found)} DEBs; 105 requested; target kernel {abi}; 4 offline-only APT resolution plans and all package acquisitions OK',flush=True)
    return current,abi

def migrate_main(original,repo,current):
    """Refresh standard main CD .deb index; leave all udeb and installer firmware intact.
    Return removed paths, clone destinations, changed index encodings.
    """
    cds=cd_indexes(original); main=cds[r.CD_INDEX]; other=set().union(*(set(d) for key,d in cds.items() if key!=r.CD_INDEX))
    removed=set(); clones={}; rewritten=[]
    for n,s in main.items():
        path=r.verify_record(original,s); assert path.startswith('pool/main/') and path.endswith('.deb'),path
        removed.add(path)
        if not VERSIONED.match(n): assert n in current,n
    for n,s in sorted(current.items()):
        f=r.fields(s); section=f.get('Section','')
        if n in other or section.startswith(('contrib/','non-free/','non-free-firmware/')): continue
        src=r.verify_record(repo,s); assert src.startswith('pool/') and src.endswith('.deb')
        if n in main: directory=PurePosixPath(r.fields(main[n])['Filename']).parent.as_posix()
        else:
            source=f.get('Source',n).split()[0]; assert NAME.fullmatch(source),source
            prefix=source[:4] if source.startswith('lib') and len(source)>=4 else source[0]
            directory=f'pool/main/{prefix}/{source}'
        dst=directory+'/'+PurePosixPath(src).name
        assert dst not in clones,dst
        clones[dst]=r.REPO+'/'+src
        rewritten.append(r.replace_field(s,'Filename',dst))
    names=by_name(rewritten); assert {n for n in main if not VERSIONED.match(n)}<=set(names)
    kernel({n:r.fields(s)['Version'] for n,s in names.items()})
    raw=b'\n\n'.join(rewritten)+b'\n\n'; updates={}
    for suffix in ('',*r.CODECS):
        key=r.CD_INDEX+suffix
        if (original/key).is_file(): updates[key]=r.CODECS[suffix][1](raw) if suffix else raw
    assert updates
    updates['dists/trixie/Release']=r.release(original,updates)
    return removed,clones,updates
