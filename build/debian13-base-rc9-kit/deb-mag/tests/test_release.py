"""RC4 source checks and mocked containerd safety regression (no live commands)."""
import ast
import hashlib
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import mag_core as m

ROOT=pathlib.Path(__file__).resolve().parents[2]

class Release(unittest.TestCase):
    def test_exact_release_core(self):
        self.assertEqual(hashlib.sha256((ROOT/'deb-mag/mag_core.py').read_bytes()).hexdigest(),
                         'f3157f42fdd5eb3780fdbed9044491ce51ef663c41c768430863978dbd108a0b')
    def test_password_alphabet(self):
        text=(ROOT/'system/firstboot.sh').read_text().split("<<'PASSWORD'\n",1)[1].split('\nPASSWORD',1)[0]
        assignments={node.targets[0].id:ast.literal_eval(node.value) for node in ast.parse(text).body if isinstance(node,ast.Assign) and isinstance(node.targets[0],ast.Name) and isinstance(node.value,ast.Constant)}
        self.assertEqual(assignments['special'],'!@#$%')
        self.assertFalse(set('IOilo01') & set(assignments['alphabet']))
    def test_sources(self):
        sources=(ROOT/'system/debian.sources').read_text()
        self.assertEqual([line for line in sources.splitlines() if line.startswith('URIs:')],['URIs: https://deb.debian.org/debian/','URIs: https://security.debian.org/debian-security/'])
        self.assertEqual(sources.count('Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg'),2)
    def test_grub_config(self):
        self.assertEqual((ROOT/'system/90-deb-mag-ssh.cfg').read_text(),'GRUB_CMDLINE_LINUX="$GRUB_CMDLINE_LINUX systemd.ssh_auto=no"\n')
        configure=(ROOT/'system/configure.sh').read_text()
        self.assertIn('install -m 644 "$payload/system/90-deb-mag-ssh.cfg" /etc/default/grub.d/90-deb-mag-ssh.cfg\necho "[DEB-BASE] Update installed GRUB configuration"\nupdate-grub\n',configure)
    def test_release_version(self):
        self.assertEqual((ROOT/'deb-mag/VERSION').read_text().strip(),'1.0.0-rc.9')
        self.assertIn('v1.0.0-rc.9',(ROOT/'system/firstboot.sh').read_text())
        self.assertIn('v1.0.0-rc.9-amd64-unattended-offline.iso',(ROOT/'build-iso.sh').read_text())

class Containerd(unittest.TestCase):
    def check_config(self, version=4, address='/run/containerd/containerd.sock', root='/var/lib/containerd', namespaces='moby\n', extra_args=False):
        with tempfile.TemporaryDirectory() as td:
            base=pathlib.Path(td)
            (base/'run/containerd').mkdir(parents=True)
            (base/'var').mkdir()
            (base/'var/run').symlink_to(base/'run',target_is_directory=True)
            (base/'var/lib/docker').mkdir(parents=True)
            (base/'var/lib/containerd').mkdir()
            proc=base/'proc/123/cmdline'; proc.parent.mkdir(parents=True)
            proc.write_bytes(b'containerd\0--config\0x\0' if extra_args else b'containerd\0')
            config=f'version = {version}\nroot = {root!r}\nstate = "/run/containerd"\n'
            config+=('[plugins."io.containerd.server.v1.grpc"]\n' if version==4 else '[grpc]\n')+f'address = {address!r}\n'
            def cmd(*args,**kw):
                if args[:2]==('containerd','config'): return SimpleNamespace(stdout=config)
                if args[0]=='ctr': return SimpleNamespace(stdout=namespaces)
                raise AssertionError(args)
            def out(*args,**kw):
                if args[0]=='docker': return '/var/lib/docker'
                if args[0]=='systemctl': return '123'
                raise AssertionError(args)
            def path(value): return base/str(value).lstrip('/')
            with patch.object(m,'P',side_effect=path),patch.object(m,'DOCKER_CONF',base/'daemon.json'),patch.object(m,'good',return_value=True),patch.object(m,'output',side_effect=out),patch.object(m,'run',side_effect=cmd):
                m.check_default_docker_data()
    def test_v4(self): self.check_config()
    def test_v4_var_run_alias(self): self.check_config(address='/var/run/containerd/containerd.sock')
    def test_legacy_versions(self):
        for version in (1,2,3): self.check_config(version=version)
    def test_custom_socket(self):
        with self.assertRaisesRegex(m.MagError,'storage/socket'): self.check_config(address='/run/custom.sock')
    def test_custom_root(self):
        with self.assertRaisesRegex(m.MagError,'storage/socket'): self.check_config(root='/data/containerd')
    def test_unknown_version(self):
        with self.assertRaisesRegex(m.MagError,'Unsupported'): self.check_config(version=5)
    def test_other_namespace(self):
        with self.assertRaisesRegex(m.MagError,'Non-Docker'): self.check_config(namespaces='moby\nk8s.io\n')
    def test_custom_cmdline(self):
        with self.assertRaisesRegex(m.MagError,'command line'): self.check_config(extra_args=True)
