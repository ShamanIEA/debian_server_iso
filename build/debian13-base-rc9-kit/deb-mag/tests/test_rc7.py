"""RC7 tests: synthetic gzip/newc fixtures, not a real Debian boot."""
import importlib.util
import gzip
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('patch_initrd', ROOT/'patch-initrd.py')
p=importlib.util.module_from_spec(spec); spec.loader.exec_module(p)

INITTAB=b'::sysinit:/sbin/reopen-console /sbin/debian-installer-startup\ntty2::askfirst:-/bin/sh\ntty3::askfirst:-/bin/sh\n'+p.LOG+b'\n'
SCRIPT=b'''#!/bin/sh
for cons in $consoles
do
    echo "/dev/$cons " >> /var/run/console-devices
done
echo "/dev/$preferred " > /var/run/console-preferred
for cons in $consoles
do
    echo "$cons::respawn:/sbin/debian-installer" >> /etc/inittab
done
kill -HUP 1
'''

def record(name,data,mode=0o100644,nlink=1,magic=b'070701',ino=1):
    name=name.encode()+b'\0'
    fields=[ino,mode,0,0,nlink,1234567,len(data),0,0,0,0,len(name),sum(data)&0xffffffff if magic==b'070702' else 0]
    h=magic+b''.join(f'{v:08x}'.encode() for v in fields)+name
    h+=b'\0'*(-len(h)%4)
    h+=data
    return h+b'\0'*(-len(h)%4)

def fixture(i=INITTAB,s=SCRIPT,magic=b'070701',extra=b''):
    raw=record('etc/inittab',i,magic=magic)+record('usr/sbin/reopen-console',s,0o100755,magic=magic,ino=2)+record('dev/tty4',b'',0o20600,ino=3)+record('other',b'unchanged',ino=4)+extra+record('TRAILER!!!',b'',mode=0,ino=5)
    return raw+b'\0'*(-len(raw)%512)

class VT(unittest.TestCase):
    def test_patch_preserves_records(self):
        raw=fixture(); result,changed=p.patch(raw)
        self.assertEqual(changed,('etc/inittab','usr/sbin/reopen-console'))
        old=list(p.records(raw)); new=list(p.records(result))
        self.assertEqual(old[2:],new[2:]); self.assertIn(p.NEW_LOG,new[0][4]); self.assertNotIn(p.LOG,new[0][4])
        self.assertIn(p.HOOK,new[1][4]); self.assertIn(p.SWITCH,new[1][4]); self.assertEqual(old[1][2][1],new[1][2][1])
    def test_console_mapping(self):
        cases=[('tty1','tty1','tty4|tty4'),('ttyS0','ttyS0','ttyS0|ttyS0'),('ttyS0','ttyS0\ntty1','ttyS0|ttyS0\ntty4'),('tty1','tty1\ntty4','tty4|tty4')]
        for preferred,consoles,expected in cases:
            r=subprocess.run(['sh','-c',p.HOOK.decode()+'\nprintf "%s|%s" "$preferred" "$consoles"','sh'],env={'PATH':'/usr/bin:/bin','preferred':preferred,'consoles':consoles},text=True,capture_output=True,check=True)
            self.assertEqual(r.stdout,expected)
    def test_crc_archive(self):
        result,_=p.patch(fixture(magic=b'070702'))
        for _,header,fields,_,data,_ in p.records(result):
            if header.startswith(b'070702'): self.assertEqual(fields[12],sum(data)&0xffffffff)
    def test_reject_unknown_layout(self):
        with self.assertRaises(ValueError): p.patch(fixture(s=b'#!/bin/sh\n:'))
    def test_reject_duplicate_inittab(self):
        with self.assertRaises(ValueError): p.patch(fixture(extra=record('etc/inittab',INITTAB)))
    def test_reject_occupied_tty1(self):
        with self.assertRaises(ValueError): p.patch(fixture(i=INITTAB+b'tty1::respawn:/bin/sh\n'))
    def test_reject_truncated(self):
        with self.assertRaises(ValueError): p.patch(fixture()[:200])
    def test_gzip_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            a=Path(td)/'a.gz'; b=Path(td)/'b.gz'; a.write_bytes(gzip.compress(fixture(),mtime=0))
            p.main(a,b); self.assertIn(p.NEW_LOG,gzip.decompress(b.read_bytes()))
    def test_both_boot_paths_disable_bterm(self):
        for name in ('isolinux.cfg','grub.cfg'):
            s=(ROOT/'installer'/name).read_text(); self.assertIn(' fb=false preseed/file=',s); self.assertLess(s.index('fb=false'),s.index('--- quiet'))
    def test_install_login_timeout(self):
        s=(ROOT/'system/configure.sh').read_text(); start=s.index('if grep -Eq \'^[[:space:]]*LOGIN_TIMEOUT'); end=s.index('\nfi',start)+3
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'login.defs'; command=s[start:end].replace('/etc/login.defs',str(path))
            for contents in ('LOGIN_TIMEOUT 60\nOTHER 7\n','#LOGIN_TIMEOUT 60\nOTHER 7\n','OTHER 7\n'):
                path.write_text(contents); subprocess.run(['bash','-ec',command],check=True); subprocess.run(['bash','-ec',command],check=True)
                active=[l for l in path.read_text().splitlines() if l.strip().startswith('LOGIN_TIMEOUT')]; self.assertEqual(active,['LOGIN_TIMEOUT 120']); self.assertIn('OTHER 7',path.read_text())
    def test_builder_protects_packages(self):
        s=(ROOT/'build-image-rc8.py').read_text()
        self.assertIn("'install.amd/initrd.gz','install.amd/vmlinuz'",s)
        self.assertIn('assert sha(original/p)==sha(verified/p)',s)
        self.assertIn("for folder in ('pool','dists','firmware','deb-base/repo','install.amd'):",s)
        self.assertIn('assert sha(expected)==sha(verified/path)',s)
