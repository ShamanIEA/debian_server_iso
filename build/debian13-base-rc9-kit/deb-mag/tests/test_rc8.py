"""Synthetic CD repository and shell fixtures; not a real ISO installation."""
from pathlib import Path
import gzip
import sys
import tempfile
import unittest
import subprocess
import hashlib

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
import rc8_iso as r


def record(root,name,version,path,depends=''):
    data=(name+' '+version).encode(); file=root/path
    file.parent.mkdir(parents=True,exist_ok=True); file.write_bytes(data)
    stanza=f'Package: {name}\nVersion: {version}\nArchitecture: amd64\nFilename: {path}\nSize: {len(data)}\nSHA256: {hashlib.sha256(data).hexdigest()}\n'
    if depends: stanza+=f'Depends: {depends}\n'
    return stanza.encode().rstrip()


def write_index(root,path,records):
    p=root/path; p.parent.mkdir(parents=True,exist_ok=True)
    raw=b'\n\n'.join(records)+b'\n\n'
    p.write_bytes(gzip.compress(raw,mtime=0) if p.suffix=='.gz' else raw)
    return raw


class Migration(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup); self.root=Path(td.name)
        self.cd=[]; self.custom=[]
        for old,new in (r.PAIRS|{r.KBUILD_OLD:r.KBUILD_NEW}).items():
            self.cd.append(record(self.root,old,r.OLD_VERSION,f'pool/main/l/linux/{old}_{r.OLD_VERSION}_amd64.deb'))
            newpath=f'pool/{new}_{r.NEW_VERSION}_amd64.deb'
            self.custom.append(record(self.root/r.REPO,new,r.NEW_VERSION,newpath))
        self.normal=record(self.root,'ordinary','1','pool/main/l/linux/ordinary_1_amd64.deb')
        self.cd.append(self.normal)
        self.udeb=record(self.root,'nic-6.12.117-di','1','pool/main/l/linux/nic-6.12.117-di_1_amd64.udeb')
        self.uraw=write_index(self.root,'dists/trixie/main/debian-installer/binary-amd64/Packages.gz',[self.udeb])
        self.raw=write_index(self.root,r.CD_INDEX+'.gz',self.cd)
        write_index(self.root,r.REPO+'/Packages',self.custom)
        self.release()

    def release(self):
        rel=self.root/'dists/trixie/Release'
        data={'main/binary-amd64/Packages':self.raw,'main/binary-amd64/Packages.gz':(self.root/(r.CD_INDEX+'.gz')).read_bytes(),
              'main/debian-installer/binary-amd64/Packages':self.uraw}
        lines=['Codename: trixie']
        for field,algo in r.ALGOS.items():
            lines.append(field+':')
            for k,v in data.items(): lines.append(f' {r.digest(v,algo)} {len(v)} {k}')
        rel.write_text('\n'.join(lines)+'\n')

    def test_virtual_uncompressed_release(self):
        self.assertFalse((self.root/r.CD_INDEX).exists())
        self.assertEqual(r.release(self.root),(self.root/'dists/trixie/Release').read_bytes())

    def test_clone_and_exact_removal(self):
        removed,clones,updates=r.migrate(self.root)
        self.assertEqual(len(removed),6); self.assertEqual(len(clones),6)
        self.assertTrue(all(p.endswith('.deb') and '6.12.117' in p for p in removed))
        self.assertTrue(all(p.startswith(r.REPO+'/pool/') for p in clones.values()))
        self.assertIn(self.normal,r.paragraphs(gzip.decompress(updates[r.CD_INDEX+'.gz'])))
        self.assertTrue(all((self.root/p).exists() for p in removed)) # planning only
        self.assertEqual(r.raw_index(self.root,'dists/trixie/main/debian-installer/binary-amd64/Packages'),self.uraw)
        self.assertEqual(set(updates),{r.CD_INDEX+'.gz'})

    def test_release_after_migration(self):
        removed,clones,updates=r.migrate(self.root)
        result=r.release(self.root,updates)
        for path,data in updates.items(): (self.root/path).write_bytes(data)
        (self.root/'dists/trixie/Release').write_bytes(result)
        for dst,src in clones.items(): (self.root/dst).write_bytes((self.root/src).read_bytes())
        for p in removed: (self.root/p).unlink()
        r.release(self.root)
        self.assertEqual(r.verify_indexes(self.root),8)

    def test_reject_corrupt_source_package(self):
        old=r.fields(self.cd[0])['Filename']; (self.root/old).write_bytes(b'wrong')
        with self.assertRaisesRegex(ValueError,'size mismatch'): r.migrate(self.root)

    def test_reject_missing_new_record(self):
        write_index(self.root,r.REPO+'/Packages',self.custom[1:])
        with self.assertRaisesRegex(ValueError,'Expected one'): r.migrate(self.root)

    def test_reject_old_dependencies(self):
        self.cd[-1]+=b'\nDepends: linux-image-6.12.117+deb13-amd64'
        write_index(self.root,r.CD_INDEX+'.gz',self.cd)
        with self.assertRaisesRegex(ValueError,'still requires'): r.migrate(self.root)

    def test_reject_real_release_mismatch(self):
        p=self.root/(r.CD_INDEX+'.gz'); p.write_bytes(gzip.compress(b'different',mtime=0))
        with self.assertRaisesRegex(ValueError,'Release .* mismatch'): r.release(self.root)

    def test_reject_path_escape(self):
        for path in ('../outside','/etc/passwd','pool/../../x'):
            with self.assertRaises(ValueError): r.safe_path(path)

    def test_reject_inconsistent_formats(self):
        (self.root/r.CD_INDEX).write_bytes(b'not matching')
        with self.assertRaisesRegex(ValueError,'Index encodings differ'): r.raw_index(self.root,r.CD_INDEX)


LIB=b'''configure_apt () {
    chroot /target apt-cdrom add </dev/null
}
apt_update () {
\tlog-output -t base-installer chroot /target apt-get update \\
\t\t|| apt_update_failed=$?

\tif [ "$apt_update_failed" ]; then
\t\twarning "apt update failed: $apt_update_failed"
\tfi
}
'''

class APT(unittest.TestCase):
    def run_patch(self,protocol,fail=''):
        # Shell fixture runs with bash because the upstream utility is an external command.
        prefix='''function log-output() {
    printf '%s\\n' "$*"
    case "$*" in *"$FAIL"*) [ -z "$FAIL" ];; *) return 0;; esac
}
info() { :; }
warning() { printf '%s\\n' "$*"; }
error() { printf '%s\\n' "$*"; }
'''
        return subprocess.run(['bash','-c',prefix+r.patch_library(LIB).decode()+'\napt_update\n', 'test'],capture_output=True,text=True,env={'PATH':'/usr/bin:/bin','PROTOCOL':protocol,'FAIL':fail})

    def test_cd_refresh(self):
        result=self.run_patch('file'); self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('apt-cdrom add',result.stdout); self.assertIn('linux-image-amd64=6.12.118-1',result.stdout)
        self.assertNotIn('apt-get update',result.stdout)

    def test_network_path_unchanged(self):
        result=self.run_patch('https'); self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('apt-get update',result.stdout); self.assertNotIn('apt-cdrom add',result.stdout)

    def test_cd_failure_stops(self):
        result=self.run_patch('file','apt-cdrom add'); self.assertNotEqual(result.returncode,0)
        self.assertIn('apt-cdrom refresh failed',result.stdout)
        self.assertNotIn('apt-get -s',result.stdout)

    def test_dependency_failure_stops(self):
        result=self.run_patch('file','apt-get -s'); self.assertNotEqual(result.returncode,0)
        self.assertIn('dependency check failed',result.stdout)

    def test_reject_unexpected_function(self):
        with self.assertRaisesRegex(ValueError,'Unknown apt_update'): r.patch_library(LIB.replace(b'apt-get update',b'apt-get upgrade'))

    def test_preserve_upstream_network_function(self):
        patched=r.patch_library(LIB)
        self.assertIn(LIB.split(b'apt_update () {\n',1)[1],patched)


class Contract(unittest.TestCase):
    def test_microcode_paths(self):
        late=(ROOT/'historical-rc8/late.sh').read_text(); config=(ROOT/'historical-rc8/configure.sh').read_text()
        for path in r.MICROCODE:
            self.assertIn('/cdrom/'+path,late); self.assertIn(Path(path).name,config)
        self.assertIn('GenuineIntel)',config); self.assertIn('AuthenticAMD)',config)
        self.assertIn('apt-get "${opts[@]}" check',config)
    def test_no_untrusted_apt(self):
        for f in ('installer/late.sh','system/configure.sh','rc8_iso.py'):
            s=(ROOT/f).read_text()
            self.assertNotIn('--allow-unauthenticated',s); self.assertNotIn('trusted=yes',s)
    def test_no_kernel_or_initrd_repack(self):
        b=(ROOT/'build-image-rc8.py').read_text()
        self.assertIn("'-rm_r','/deb-base/payload','/install.amd/xen'",b)
        self.assertIn("'-clone','/'+src,'/'+path",b)
        self.assertIn("'install.amd/initrd.gz','install.amd/vmlinuz'",b)
        self.assertNotIn("'-map',patched_initrd",b)
