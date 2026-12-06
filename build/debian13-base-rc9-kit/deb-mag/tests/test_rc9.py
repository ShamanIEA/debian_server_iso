"""RC9: actual BusyBox renderer, CPIO preservation and source policy contracts."""
from pathlib import Path
import unittest, subprocess, importlib.util, re, sys, shutil, tempfile
from unittest.mock import patch
from test_rc7 import fixture, record, p as rc7
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
def mod(name):
    s=importlib.util.spec_from_file_location(name,ROOT/(name+'.py'));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
ui=mod('patch-progress'); repo=mod('refresh_repo')
LOG=["syslogd started", "main-menu: Menu item 'disk-detect' selected", 'deb-base: Selected disk /dev/sda (gpt); all existing data on this disk will be erased', 'kernel: Adding 3146748k swap on /dev/sda2', "main-menu: Menu item 'bootstrap-base' selected", "main-menu: Menu item 'grub-installer' selected", 'grub-install ran successfully', 'deb-base: [1/3] Copying signed offline repository and configuration', '[DEB-BASE] Install requested packages and dependencies', '[DEB-BASE] Configure accounts, locale and network', '[DEB-BASE] RC9 VALIDATION START','[DEB-BASE] RC9 VALIDATION OK', 'deb-base: [3/3] Custom configuration complete','deb-base: RC9 FINAL VALIDATION OK']
def render(lines,rows=25,cols=80):
    cmd=['busybox','awk'] if shutil.which('busybox') else ['awk']
    return subprocess.run(cmd+['-v',f'rows={rows}','-v',f'cols={cols}','-v','elapsed=125','-v','mode=UEFI','-f',str(ROOT/'installer/progress.awk')],input='\n'.join(lines)+'\n',text=True,capture_output=True,check=True).stdout
class Display(unittest.TestCase):
    def test_stage_markers(self):
        for i,k in enumerate([1,2,3,4,5,6,8,9,10,11]):
            with self.subTest(stage=i+1):
                f=render(LOG[:k]);self.assertIn(f'Completed: {i}/10',f);self.assertIn(f'{i+1:02}/10 [RUN]',f)
    def test_completion_requires_validation(self):
        self.assertIn('Completed: 10/10',render(LOG)); self.assertIn('Completed: 9/10',render(LOG[:-1]))
    def test_explicit_error_stops_progress(self):
        f=render(LOG[:4]+['deb-base: STOP: invalid target']+LOG[4:]);self.assertIn('04/10 [ERR]',f);self.assertIn('Completed: 3/10',f)
    def test_known_warning_not_failure(self):
        f=render(LOG[:8]+['warning: Failed to get debconf answer']);self.assertNotIn('[ERR]',f)
    def test_dimensions_and_timer(self):
        for rows,cols in [(25,80),(30,120),(50,160),(25,60)]:
            f=render(LOG,rows,cols);self.assertIn('00:02:05',f);self.assertIn('LIVE LOG',f)
            if cols>=76: self.assertIn(f'\x1b[4;{int((cols-1)*.3)}H',f)
            for m in re.finditer(r'\x1b\[(\d+);(\d+)H',f): self.assertLessEqual(int(m[1]),rows); self.assertLess(int(m[2]),cols)
    def test_sanitization(self):
        f=render(LOG[:8]+['\x1b[31m untrusted \x07 line']);self.assertNotIn('\x07',f);self.assertNotIn('\x1b[31m',f)
    def test_cpio_preservation(self):
        raw,_=rc7.patch(fixture(extra=record('usr/bin',b'',mode=0o40755,ino=6)))
        out=ui.patch(raw);before={r[0]:r for r in rc7.records(raw)};after={r[0]:r for r in rc7.records(out)}
        self.assertEqual(len(after),len(before)+2);self.assertIn(b'tty1::respawn:/usr/bin/deb-base-ui',after[b'etc/inittab'][4])
        for key in before:
            if key!=b'etc/inittab': self.assertEqual(before[key][5],after[key][5])
        self.assertEqual(after[b'usr/bin/deb-base-ui'][2][1],0o100755)
    def test_reject_unpatched_initrd(self):
        with self.assertRaises(ValueError):ui.patch(fixture())
class Packages(unittest.TestCase):
    def test_requested_105(self):
        pkgs=(ROOT/'system/requested-packages.txt').read_text().splitlines();self.assertEqual(len(pkgs),105);self.assertEqual(len(set(pkgs)),105);self.assertTrue(repo.NEW<=set(pkgs));self.assertNotIn('crowdsec',pkgs)
    def test_disabled_services(self):
        s=(ROOT/'system/configure.sh').read_text();self.assertIn('systemctl disable fail2ban.service unattended-upgrades.service apt-daily.timer apt-daily-upgrade.timer',s)
        conf=(ROOT/'system/99zz-deb-base-periodic.conf').read_text();self.assertIn('APT::Periodic::Enable "0";',conf);self.assertIn('APT::Periodic::Unattended-Upgrade "0";',conf)
        self.assertIn('apt-listchanges apt-listchanges/confirm boolean false',s)
    def test_solver_plan(self):
        names=['linux-image-amd64','linux-headers-amd64','linux-image-6.12.118+deb13-amd64','linux-headers-6.12.118+deb13-amd64','httpie'];txt='\n'.join(f'Inst {n} ({"6.12.118-1" if n.startswith("linux-") else "1"} repo [amd64])' for n in names)
        with patch.object(repo,'output',return_value=txt):
            result=repo.plan([],names); self.assertEqual(set(result),set(names)); self.assertEqual(repo.kernel(result),'6.12.118+deb13-amd64')
        with patch.object(repo,'output',return_value=txt+'\nInst linux-image-6.12.117+deb13-amd64 (6.12.117-1 repo [amd64])'):
            with self.assertRaises(AssertionError):repo.kernel(repo.plan([],names))
    def test_active_builder_protection(self):
        b=(ROOT/'build-image.py').read_text();self.assertIn('795b77d531e8b030dabf96cb2b26c34cd8e1a6b1a404d843b2ce66300e27d176',b);self.assertIn("for folder in ('pool','dists','firmware','install.amd','boot/grub')",b);self.assertIn('progress.main',b);self.assertIn('repo.migrate_main',b)
    def test_apt_trust_and_microcode(self):
        s=(ROOT/'system/configure.sh').read_text();self.assertIn('signed-by=/etc/apt/keyrings/deb-base-offline.gpg',s);self.assertIn('GenuineIntel)',s);self.assertIn('AuthenticAMD)',s);self.assertNotIn('trusted=yes',s)

class RefreshChecks(unittest.TestCase):
    def test_kernel_dynamic(self):
        abi='6.12.123+deb13-amd64'; plan={'linux-image-'+abi:'6.12.123-1','linux-headers-'+abi:'6.12.123-1','linux-image-amd64':'6.12.123-1','linux-headers-amd64':'6.12.123-1'}
        self.assertEqual(repo.kernel(plan),abi)
        plan['linux-headers-'+abi]='wrong'
        with self.assertRaises(AssertionError): repo.kernel(plan)
    def test_no_old_kernel_names(self):
        self.assertTrue(repo.VERSIONED.match('linux-kbuild-6.12.118+deb13')); self.assertFalse(repo.VERSIONED.match('linux-image-amd64'))
    def test_stable_only(self):
        self.assertNotIn('backports',repo.MIRRORS); self.assertNotIn('unstable',repo.MIRRORS); self.assertEqual(repo.MIRRORS.count('signed-by='),3)
    def test_final_marker(self):
        self.assertIn('Completed: 9/10',render(LOG[:-1]))
        self.assertIn('Completed: 10/10',render(LOG[:-1]+['deb-base: RC9 total installer elapsed: 256 seconds',LOG[-1]]))
        self.assertIn('00:04:16',render(LOG[:-1]+['deb-base: RC9 total installer elapsed: 256 seconds',LOG[-1]]))

class CDRefresh(unittest.TestCase):
    def test_refresh_main_preserves_firmware_and_udeb(self):
        import gzip
        import rc8_iso as r
        from test_rc8 import record, write_index
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/'old'; fresh=Path(td)/'new'; root.mkdir(); fresh.mkdir()
            abi='6.12.118+deb13-amd64'; newabi='6.12.123+deb13-amd64'
            oldnames=['linux-image-amd64','linux-headers-amd64','linux-image-'+abi,'linux-headers-'+abi,'ordinary']
            newnames=['linux-image-amd64','linux-headers-amd64','linux-image-'+newabi,'linux-headers-'+newabi,'ordinary','new-dependency']
            main=[record(root,n,'1',f'pool/main/l/linux/{n}_1_amd64.deb') for n in oldnames]
            new=[record(fresh,n,'2',f'pool/{n}_2_amd64.deb') for n in newnames]
            fw=record(root,'intel-microcode','1','pool/non-free-firmware/i/intel-microcode/intel-microcode_1_amd64.deb')
            newfw=record(fresh,'intel-microcode','2','pool/intel-microcode_2_amd64.deb')
            ud=record(root,'nic-modules-6.12.117-di','1','pool/main/l/linux/nic-modules_1_amd64.udeb')
            raw=write_index(root,r.CD_INDEX+'.gz',main)
            uraw=write_index(root,'dists/trixie/main/debian-installer/binary-amd64/Packages.gz',[ud])
            fraw=write_index(root,'dists/trixie/non-free-firmware/binary-amd64/Packages.gz',[fw])
            entries={'main/binary-amd64/Packages':raw,'main/binary-amd64/Packages.gz':(root/(r.CD_INDEX+'.gz')).read_bytes(),'main/debian-installer/binary-amd64/Packages':uraw,'non-free-firmware/binary-amd64/Packages':fraw}
            rel=['Codename: trixie','SHA256:']+[f' {r.digest(v)} {len(v)} {k}' for k,v in entries.items()]
            (root/'dists/trixie/Release').write_text('\n'.join(rel)+'\n')
            removed,clones,updates=repo.migrate_main(root,fresh,repo.by_name(new+[newfw]))
            self.assertEqual(len(removed),len(oldnames));self.assertEqual(len(clones),len(newnames))
            self.assertTrue(all(x.endswith('.deb') and '/main/' in x for x in removed))
            self.assertNotIn(r.fields(fw)['Filename'],removed);self.assertNotIn(r.fields(ud)['Filename'],removed)
            updated=repo.by_name(r.paragraphs(gzip.decompress(updates[r.CD_INDEX+'.gz'])))
            self.assertEqual(set(updated),set(newnames)); self.assertEqual(repo.kernel({n:r.fields(s)['Version'] for n,s in updated.items()}),newabi)
            self.assertEqual(r.raw_index(root,'dists/trixie/main/debian-installer/binary-amd64/Packages'),uraw)
            self.assertEqual(r.raw_index(root,'dists/trixie/non-free-firmware/binary-amd64/Packages'),fraw)
