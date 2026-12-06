"""RC6: boot configuration and archive handling; no live system mutations."""
import contextlib
import copy
import io
import pathlib
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import mag_core as m

ROOT=pathlib.Path(__file__).resolve().parents[2]

class Boot(unittest.TestCase):
    def test_bios_menu(self):
        text=(ROOT/'installer/isolinux.cfg').read_text()
        self.assertIn('UI menu.c32\n',text); self.assertIn('TIMEOUT 30\n',text)
        self.assertEqual(sum(l.startswith('LABEL ') for l in text.splitlines()),1)
        self.assertNotIn('debbase.reinstall',text)
    def test_uefi_menu(self):
        text=(ROOT/'installer/grub.cfg').read_text()
        self.assertIn('set timeout=3\n',text); self.assertIn('set timeout_style=menu\n',text)
        self.assertEqual(text.count('menuentry '),1); self.assertNotIn('debbase.reinstall',text)
    def test_force_uefi(self):
        self.assertEqual((ROOT/'installer/preseed.cfg').read_text().count('d-i partman-efi/non_efi_system boolean true\n'),1)
    def test_password_timeout(self):
        first=(ROOT/'system/firstboot.sh').read_text()
        configure=(ROOT/'system/configure.sh').read_text()
        self.assertIn('LOGIN_TIMEOUT 120',configure)
        self.assertNotIn('welcome-hide.timer',first+configure)
        self.assertNotIn('Automatically hidden',first)
        self.assertFalse((ROOT/'system/deb-mag-welcome-hide.timer').exists())
        self.assertFalse((ROOT/'system/deb-mag-welcome-hide.service').exists())
        self.assertIn('hide-welcome.sh login',(ROOT/'root/.profile').read_text())
        self.assertIn('flock -x 9',(ROOT/'system/hide-welcome.sh').read_text())
    def test_builder_exec_tmp(self):
        self.assertIn('TMPDIR=/work/test-tmp bash /work/kit/test-kit.sh',(ROOT/'build-iso.sh').read_text())
    def test_boot_checksum_updates(self):
        s=(ROOT/'build-image-rc8.py').read_text()
        self.assertIn('if path in updates or path in removed',s); self.assertIn('md5(p)}  ./{path}',s)
        self.assertIn("updates={'isolinux/isolinux.cfg':menu_config}",s); self.assertIn("'boot/grub/grub.cfg'",s)

class Archives(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base=pathlib.Path(self.temp.name); self.arc=self.base/'deb-mag-config-test.tar.gz'
    def create(self, entries):
        with tarfile.open(self.arc,'w:gz') as t:
            for name,data in entries:
                info=tarfile.TarInfo(name)
                if isinstance(data,tuple): info.type=tarfile.SYMTYPE; info.linkname=data[0]; t.addfile(info)
                else: info.size=len(data); t.addfile(info,io.BytesIO(data))
        self.arc.chmod(0o600)
    def test_read_legacy(self):
        self.create([('etc/hostname',b'debian-base\n'),('etc/localtime',('/usr/share/zoneinfo/Europe/Moscow',))])
        self.assertEqual(m.read_manual_archive(self.arc),{pathlib.Path('/etc/hostname'):b'debian-base\n'})
    def test_reject_traversal(self):
        self.create([('../bad',b'x')]); self.assertRaises(m.MagError,m.read_manual_archive,self.arc)
    def test_reject_absolute(self):
        self.create([('/etc/hostname',b'x')]); self.assertRaises(m.MagError,m.read_manual_archive,self.arc)
    def test_reject_symlink(self):
        self.create([('etc/hosts',('/root/.ssh/authorized_keys',))]); self.assertRaises(m.MagError,m.read_manual_archive,self.arc)
    def test_reject_duplicate(self):
        self.create([('etc/hosts',b'x'),('etc/hosts',b'y')]); self.assertRaises(m.MagError,m.read_manual_archive,self.arc)
    def test_reject_public_permissions(self):
        self.create([('etc/hosts',b'x')]); self.arc.chmod(0o644); self.assertRaises(m.MagError,m.read_manual_archive,self.arc)
    def test_reject_truncated_gzip(self):
        self.create([('etc/hosts',b'x')]); self.arc.write_bytes(self.arc.read_bytes()[:-6]); self.assertRaises((EOFError,OSError),m.read_manual_archive,self.arc)
    def test_manual_menu_discovers_archive(self):
        self.create([('etc/hosts',b'x')])
        with patch.object(m,'MANUAL_DIR',self.base),patch.object(m,'BACK',self.base/'back'),patch.object(m,'real_system'),patch.object(m,'lock',return_value=contextlib.nullcontext()),patch.object(m,'ask',return_value='1'),patch.object(m,'manual_restore') as restore:
            m.restore_setting(); restore.assert_called_once_with(self.arc)
    def test_plan_hostname_and_skip_fstab(self):
        files={pathlib.Path('/etc/hostname'):b'new-host\n',pathlib.Path('/etc/hosts'):b'127.0.0.1 localhost\n',m.FSTAB:b'UUID=other / ext4 defaults 0 1\n'}
        plans=m.manual_plan(files); self.assertEqual(len(plans),1); self.assertEqual(plans[0][0],'hostname'); self.assertNotIn(m.FSTAB,plans[0][1])
    def test_plan_firewall_pair(self):
        p=copy.deepcopy(m.DEFAULT_FW); files={m.FW:m.json_text(p).encode(),m.SSHFILE:m.render_ssh(52526,False).encode(),m.V4FILE:m.render_fw(p,4).encode(),m.V6FILE:m.render_fw(p,6).encode()}
        plans=m.manual_plan(files); self.assertEqual(plans[0][0],'ssh-firewall'); self.assertEqual(len(plans[0][1]),4)
        files[m.V4FILE]=b'bad'; self.assertRaises(m.MagError,m.manual_plan,files)
    def test_plan_network(self):
        p=copy.deepcopy(m.DEFAULT_STATE); files={m.NET:m.json_text(p).encode(),m.DEFAULT_NET:m.render_network(p).encode(),m.DNSFILE:m.render_dns(p).encode(),m.IPV6FILE:m.render_ipv6(p).encode()}
        self.assertEqual(m.manual_plan(files)[0][0],'network'); files[m.DNSFILE]=b'bad'; self.assertRaises(m.MagError,m.manual_plan,files)
    def exercise(self, fail=False, approve=True):
        a=self.base/'a'; b=self.base/'b'; a.write_text('old-a'); b.write_text('old-b'); events=[]
        plans=[('language',{a:b'new-a'},{}),('journal',{b:b'new-b'}, {})]
        # Avoid the real menu validator in this fixture by using two non-network categories.
        plans[0]=('apt',{a:b'new-a'}, {})
        def activate(meta):
            events.append(meta['kind'])
            if fail and meta['kind']=='journal' and b.read_text()=='new-b': raise m.MagError('simulated activation failure')
        with patch.object(m,'BACK',self.base/'back'),patch.object(m,'LOG',self.base/'log'),patch.object(m,'read_manual_archive',return_value={}),patch.object(m,'manual_plan',return_value=plans),patch.object(m,'capture_runtime',return_value={}),patch.object(m,'activate_restored',side_effect=activate),patch.object(m,'ask',return_value='all'),patch.object(m,'yes',return_value=approve) as yes:
            if fail: self.assertRaisesRegex(m.MagError,'simulated',m.manual_restore,self.arc)
            else: m.manual_restore(self.arc)
            yes.assert_called_once()
        expected='new' if approve and not fail else 'old'; self.assertEqual(a.read_text(),expected+'-a'); self.assertEqual(b.read_text(),expected+'-b')
        if fail: self.assertEqual(events,['apt','journal','journal','apt'])
        if not approve: self.assertEqual(events,[])
    def test_apply_all(self): self.exercise()
    def test_rollback_all(self): self.exercise(fail=True)
    def test_decline(self): self.exercise(approve=False)
    def test_export_then_restore_visible(self):
        f=self.base/'fixture'; f.write_text('example')
        with patch.object(m,'MANUAL_DIR',self.base),patch.object(m,'manual_archive_paths',return_value=[f]),patch.object(m,'real_system'),patch.object(m,'lock',return_value=contextlib.nullcontext()),patch.object(m,'yes',return_value=True):
            m.deb_mag_backup(); paths=m.manual_archives(); self.assertEqual(len(paths),1); self.assertEqual(m.read_manual_archive(paths[0])[f],b'example')
