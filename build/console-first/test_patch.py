#!/usr/bin/env python3
"""Offline regression tests; never call a real service or edit system files."""
import contextlib
import importlib.util
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock
from patch_payload import patch_core, change_text

HERE=pathlib.Path(__file__).resolve().parent
KIT=HERE.parent/'debian13-base-rc9-kit'

def load_module():
    if len(sys.argv)>1 and sys.argv[1].endswith('mag_core.py'):
        path=pathlib.Path(sys.argv.pop(1))
        spec=importlib.util.spec_from_file_location('candidate_mag',path)
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    path=KIT/'deb-mag/mag_core.py'
    module=types.ModuleType('candidate_mag')
    module.__file__=str(path)
    exec(compile(patch_core(path.read_text()),str(path),'exec'),module.__dict__)
    return module

M=load_module()
SAFE=dict(permitrootlogin='no',passwordauthentication='no',
          pubkeyauthentication='yes',kbdinteractiveauthentication='no',port='52526')

class ConsoleFirst(unittest.TestCase):
    def setUp(self):
        stack=contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.command=stack.enter_context(mock.patch.object(M,'run'))
        self.verify=stack.enter_context(mock.patch.object(M,'verify_ssh_listener'))
        stack.enter_context(mock.patch.multiple(M,real_system=mock.DEFAULT,
            ask=mock.Mock(return_value='admin'),local_user=mock.Mock(return_value=types.SimpleNamespace(pw_gid=1000,pw_dir='/home/admin')),
            ssh_effective=mock.Mock(return_value=SAFE),ssh_ports=mock.Mock(return_value=[52526]),
            check_firewall_live=mock.DEFAULT,yes=mock.Mock(return_value=True),say=mock.DEFAULT,
            lock=mock.Mock(side_effect=contextlib.nullcontext),
            good=mock.Mock(side_effect=lambda *a,**kw: a[0]=='runuser'),
            load_fw=mock.Mock(return_value={'tcp':[52526],'udp':[]})))
        stack.enter_context(mock.patch.object(M.grp,'getgrnam',return_value=types.SimpleNamespace(gr_gid=27)))
        stack.enter_context(mock.patch.object(M.os,'getgrouplist',return_value=[1000,27]))

    def test_default_firewall(self):
        self.assertEqual(M.DEFAULT_FW,{'tcp':[],'udp':[]})
        for v in (4,6):
            rules=M.render_fw(M.DEFAULT_FW,v)
            self.assertIn(':INPUT DROP ',rules)
            self.assertIn(':OUTPUT ACCEPT ',rules)
            self.assertNotIn('-p tcp',rules)

    def test_enable(self):
        M.ssh_enable_service()
        self.command.assert_any_call('systemctl','disable','--now','ssh.socket')
        self.command.assert_any_call('systemctl','enable','--now','ssh.service')
        self.verify.assert_called_once_with(52526)

    def test_firewall_required(self):
        M.load_fw.return_value={'tcp':[],'udp':[]}
        with self.assertRaises(M.MagError): M.ssh_enable_service()
        self.command.assert_not_called()

    def test_key_required(self):
        M.good.return_value=False
        M.good.side_effect=None
        with self.assertRaises(M.MagError): M.ssh_enable_service()
        self.command.assert_not_called()

    def test_root_ssh_denied(self):
        M.ssh_effective.return_value={**SAFE,'permitrootlogin':'yes'}
        with self.assertRaises(M.MagError): M.ssh_enable_service()
        self.command.assert_not_called()

    def test_failed_listener_disables_service(self):
        self.verify.side_effect=M.MagError('no listener')
        with self.assertRaises(M.MagError): M.ssh_enable_service()
        self.command.assert_any_call('systemctl','disable','--now','ssh.service')

    def test_disable(self):
        M.ssh_disable_service()
        self.command.assert_any_call('systemctl','disable','--now','ssh.socket')
        self.command.assert_any_call('systemctl','disable','--now','ssh.service')

    def test_inactive_port_change_does_not_start_or_open_ssh(self):
        with tempfile.TemporaryDirectory() as d:
            config=pathlib.Path(d)/'sshd.conf'
            config.write_text('# Managed by deb-mag\nPort 52526\nPermitRootLogin no\nPasswordAuthentication no\nPubkeyAuthentication yes\nAuthenticationMethods publickey\n')
            M.ssh_ports.return_value=[2222]
            M.ssh_effective.return_value={**SAFE,'port':'2222'}
            def apply(kind,paths,action,runtime=None,precheck=None):
                self.assertEqual(kind,'ssh')
                precheck()
                action()
            with mock.patch.multiple(M,SSHFILE=config,
                    ssh_values=mock.Mock(return_value=SAFE),
                    apply_change=mock.Mock(side_effect=apply)):
                M.ssh_apply({'port':'2222'})
            self.assertIn('Port 2222\n',config.read_text())
            self.assertEqual([c.args for c in self.command.call_args_list],[('sshd','-t')])
            self.verify.assert_not_called()

if __name__=='__main__':
    unittest.main()
