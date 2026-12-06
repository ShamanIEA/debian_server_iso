import contextlib
import copy
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch, call
import mag_core as m

class RC3(unittest.TestCase):
    def test_sequential_menu(self):
        groups=m.read_json(m.MENU)['groups']
        self.assertEqual([len(g['commands']) for g in groups],[10,8,3,4,5])
        self.assertEqual([c['number'] for g in groups for c in g['commands']],list(range(1,31)))
    def test_account_validation(self):
        self.assertEqual(m.account_name('my-user'),'my-user')
        for name in ('-root','a b','a/b','a;id',''):
            with self.assertRaises(m.MagError): m.account_name(name)
    def test_missing_group_creates_only_after_y(self):
        with patch.object(m,'local_user',return_value=SimpleNamespace(pw_gid=1000)), patch.object(m.grp,'getgrnam',side_effect=KeyError), patch.object(m,'yes',return_value=True) as yes, patch.object(m,'lock',return_value=contextlib.nullcontext()), patch.object(m,'run') as run:
            m.change_membership('alice','developers',True)
            yes.assert_called_once()
            self.assertEqual(run.call_args_list,[call('groupadd','--','developers'),call('usermod','-aG','developers','--','alice')])
    def test_missing_group_decline(self):
        with patch.object(m,'local_user',return_value=SimpleNamespace(pw_gid=1000)), patch.object(m.grp,'getgrnam',side_effect=KeyError), patch.object(m,'yes',return_value=False), patch.object(m,'run') as run:
            m.change_membership('alice','developers',True); run.assert_not_called()
    def test_missing_special_group(self):
        with patch.object(m,'local_user',return_value=SimpleNamespace(pw_gid=1000)), patch.object(m.grp,'getgrnam',side_effect=KeyError), patch.object(m,'run') as run:
            for group in ('sudo','docker'):
                with self.assertRaises(m.MagError): m.change_membership('alice',group,True)
            run.assert_not_called()
    def test_group_creation_rollback(self):
        with patch.object(m,'local_user',return_value=SimpleNamespace(pw_gid=1000)), patch.object(m.grp,'getgrnam',side_effect=KeyError), patch.object(m,'yes',return_value=True), patch.object(m,'lock',return_value=contextlib.nullcontext()), patch.object(m,'run',side_effect=[None,m.MagError('fail'),None]) as run:
            with self.assertRaises(m.MagError): m.change_membership('alice','developers',True)
            self.assertEqual(run.call_args_list[-1],call('groupdel','--','developers',check=False))
    def test_existing_membership_noop(self):
        with patch.object(m,'local_user',return_value=SimpleNamespace(pw_gid=1000)), patch.object(m.grp,'getgrnam',return_value=SimpleNamespace(gr_gid=1234)), patch.object(m.os,'getgrouplist',return_value=[1000,1234]), patch.object(m,'yes') as yes, patch.object(m,'run') as run:
            m.change_membership('alice','developers',True); yes.assert_not_called(); run.assert_not_called()
    def test_primary_group_protected(self):
        with patch.object(m,'local_user',return_value=SimpleNamespace(pw_gid=1000)), patch.object(m.grp,'getgrnam',return_value=SimpleNamespace(gr_gid=1000)), patch.object(m,'run') as run:
            with self.assertRaises(m.MagError): m.change_membership('alice','alice',False)
            run.assert_not_called()
    def test_scoped_firewall_rule(self):
        s=copy.deepcopy(m.DEFAULT_FW); s['rules']=[m.make_rule('tcp','8000-8010',4,'192.168.254.0/24','wg0')]
        self.assertIn('-s 192.168.254.0/24 -i wg0 -p tcp -m tcp --dport 8000:8010 -j ACCEPT',m.render_fw(s,4))
        self.assertNotIn('8000:8010',m.render_fw(s,6))
    def test_fw_rule_validation(self):
        for args in [('tcp','0',4),('udp','90-80',4),('tcp','80',6,'192.0.2.1'),('tcp','80;id',4),('tcp','80',4,'any','x\ny')]:
            with self.assertRaises((ValueError,m.MagError)): m.make_rule(*args)
    def test_forward_policy_is_separate(self):
        s=copy.deepcopy(m.DEFAULT_FW); s['forward_policy']='ACCEPT'
        self.assertIn(':FORWARD ACCEPT [0:0]',m.render_fw(s,4)); self.assertIn(':INPUT DROP [0:0]',m.render_fw(s,4))
    def test_rule_normalization(self):
        a='-A INPUT -i wg0 -s 192.0.2.4 -p tcp -m tcp --dport 80 -j ACCEPT'
        b='-A INPUT -s 192.0.2.4/32 -i wg0 -p tcp -m tcp --dport 80 -j ACCEPT'
        self.assertEqual(m.normalized_rules(a),m.normalized_rules(b))
    def test_route_rendering(self):
        state=copy.deepcopy(m.DEFAULT_STATE); route=m.route_record('192.0.2.7/24','192.168.254.254','100'); state['interfaces']['ens18']={'routes':[route]}
        self.assertIn('Destination=192.0.2.0/24\nGateway=192.168.254.254\nMetric=100',m.render_network(state,'ens18'))
        self.assertNotIn('Destination=192.0.2.0/24',m.render_network(state))
    def test_ipv6_route_respects_disable(self):
        state=copy.deepcopy(m.DEFAULT_STATE); state['interfaces']['ens18']={'routes':[m.route_record('2001:db8:1::/64','fe80::1','100')]}
        self.assertNotIn('Destination=2001:db8:1::/64',m.render_network(state,'ens18'))
        state['ipv6_enabled']=True; self.assertIn('Destination=2001:db8:1::/64',m.render_network(state,'ens18'))
    def test_invalid_routes(self):
        for args in [('0.0.0.0/0','192.0.2.1','100'),('192.0.2.0/24','::1','100'),('192.0.2.0/24','192.0.2.1','-1')]:
            with self.assertRaises((ValueError,m.MagError)): m.route_record(*args)
    def test_route_runtime_verified(self):
        state=copy.deepcopy(m.DEFAULT_STATE); state['interfaces']['ens18']={'routes':[m.route_record('192.0.2.0/24','192.168.254.254','100')]}
        with patch.object(m,'output',return_value='1'), patch.object(m,'run',return_value=SimpleNamespace(stdout='[{"dst":"192.0.2.0/24","gateway":"192.168.254.254","metric":100}]')) as run:
            m.check_managed_routes(m.DEFAULT_STATE,state); run.assert_called_once()
    def test_ssh_root_alias(self):
        with patch.object(m,'run',return_value=SimpleNamespace(stdout='permitrootlogin without-password\nport 52526\n')):
            self.assertEqual(m.ssh_effective('root')['permitrootlogin'],'prohibit-password')
    def test_service_name_injection_rejected(self):
        with patch.object(m,'real_system'), patch.object(m,'select_menu',return_value=4), patch.object(m,'ask',return_value='--help'), patch.object(m,'run') as run:
            with self.assertRaises(m.MagError): m.service_setting()
            run.assert_not_called()
    def test_apt_simulation_decline(self):
        with patch.object(m,'real_system'), patch.object(m,'select_menu',return_value=4), patch.object(m,'run',return_value=SimpleNamespace(stdout='plan')) as run, patch.object(m,'yes',return_value=False), patch.object(m,'apt_action') as action:
            m.update_setting(); run.assert_called_once_with('apt-get','-s','dist-upgrade',timeout=120); action.assert_not_called()
    def test_forwarding_changes_only_selected_family(self):
        with tempfile.TemporaryDirectory() as d:
            f=pathlib.Path(d)/'forward.conf'; f.write_text('net.ipv6.conf.all.forwarding = 1\n')
            with patch.object(m,'FORWARD_FILE',f),patch.object(m,'run',return_value=SimpleNamespace(stdout='0\n')) as run,patch.object(m,'yes',return_value=True),patch.object(m,'apply_change',side_effect=lambda kind,paths,action,runtime:action()):
                m.forwarding(4,True)
                self.assertIn('net.ipv6.conf.all.forwarding = 1',f.read_text()); self.assertIn('net.ipv4.ip_forward = 1',f.read_text())
                self.assertEqual([c for c in run.call_args_list if c.args[:2]==('sysctl','-w')],[call('sysctl','-w','net.ipv4.ip_forward=1')])

if __name__=='__main__': unittest.main()
