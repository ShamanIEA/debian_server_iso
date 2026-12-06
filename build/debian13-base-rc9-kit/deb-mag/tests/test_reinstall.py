"""Run select-disk logic in an isolated fake device tree. No real disks touched."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]

class Reinstall(unittest.TestCase):
    def simulate(self, disks='/dev/sda', sectors=20971520, efi=False, marker=False, exists=True):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            (p/'bin').mkdir(); (p/'block').mkdir(); (p/'dev').mkdir()
            if efi: (p/'efi').mkdir()
            (p/'confmodule').write_text('db_set() { printf "%s=%s\\n" "$1" "$2"; }\n')
            for disk in disks.split():
                name=Path(disk).name
                (p/'block'/name).mkdir(); (p/'block'/name/'size').write_text(str(sectors)+'\n')
                if exists: (p/'dev'/name).touch()
            for name, script in {
                'list-devices':'printf "%s\\n" "$DISKS"',
                'logger':':',
                'blkid':'printf "blkid was unexpectedly called\\n" >&2; if [ "$MARKER" = 1 ]; then echo \'/dev/sda1: LABEL="DEB13BASE"\'; fi'
            }.items():
                f=p/'bin'/name; f.write_text('#!/bin/sh\n'+script+'\n'); f.chmod(0o755)
            text=(ROOT/'installer/select-disk.sh').read_text()
            # Substitute only kernel/device interfaces and the deliberate stop loop.
            for a,b in [('/usr/share/debconf/confmodule',str(p/'confmodule')),('/sys/class/block',str(p/'block')),('/sys/firmware/efi',str(p/'efi')),('/dev/tty1',str(p/'tty4')),('[ -b "$disk" ]',f'[ -f "{p}/dev/${{disk##*/}}" ]'),('while :; do sleep 60; done','exit 77')]:
                self.assertIn(a,text); text=text.replace(a,b)
            env={**os.environ,'PATH':str(p/'bin')+':'+os.environ['PATH'],'DISKS':disks,'MARKER':str(int(marker))}
            r=subprocess.run(['sh','-c',text],env=env,capture_output=True,text=True,timeout=5)
            self.assertNotIn('blkid was unexpectedly called',r.stderr)
            return r,(p/'tty4').read_text() if (p/'tty4').exists() else ''
    def success(self, label, **kw):
        r,stop=self.simulate(**kw)
        self.assertEqual(r.returncode,0,r.stderr); self.assertEqual(stop,'')
        self.assertIn('partman-partitioning/choose_label='+label,r.stdout)
        self.assertIn('partman-auto/disk=/dev/sda',r.stdout)
        self.assertIn('grub-installer/bootdev=/dev/sda',r.stdout)
    def test_bios_blank(self): self.success('msdos')
    def test_bios_existing_marker(self): self.success('msdos',marker=True)
    def test_uefi_blank(self): self.success('gpt',efi=True)
    def test_uefi_existing_marker(self): self.success('gpt',efi=True,marker=True)
    def rejected(self, message, **kw):
        r,stop=self.simulate(**kw); self.assertEqual(r.returncode,77); self.assertIn(message,stop); self.assertEqual(r.stdout,'')
    def test_no_disk(self): self.rejected('Exactly one',disks='')
    def test_two_disks(self): self.rejected('Exactly one',disks='/dev/sda /dev/sdb')
    def test_nonblock(self): self.rejected('not a block device',exists=False)
    def test_unsupported(self): self.rejected('Unsupported target disk',disks='/dev/loop0')
    def test_small(self): self.rejected('smaller than 10 GiB',sectors=20971519)
    def test_large_bios(self): self.rejected('BIOS disk',sectors=4294967296)
    def test_large_uefi(self): self.success('gpt',sectors=4294967296,efi=True)
    def test_preseed_confirmations(self):
        text=(ROOT/'installer/preseed.cfg').read_text()
        for key in ('partman-partitioning/confirm_write_new_label','partman/confirm','partman/confirm_nooverwrite','partman-lvm/device_remove_lvm','partman-md/device_remove_md','partman-lvm/confirm','partman-lvm/confirm_nooverwrite'):
            self.assertIn(f'd-i {key} boolean true\n',text)
        self.assertIn('d-i partman-auto/method string regular\n',text)
        self.assertNotIn('debbase.reinstall', (ROOT/'installer/select-disk.sh').read_text())
    def test_builder_maps_and_hashes(self):
        text=(ROOT/'build-image-rc8.py').read_text()
        self.assertIn("match[1].lower()==EXPECTED",text); self.assertIn("assert sha(source)==EXPECTED",text)
        for name in ('select-disk.sh','late.sh'):
            self.assertIn(f"'-map',stage/'{name}','/deb-base/{name}'",text)
            self.assertIn(f"'deb-base/{name}'",text)
        self.assertIn('assert sha(p)==sha(verified/path)',text)
