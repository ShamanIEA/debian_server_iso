#!/usr/bin/env python3
import copy
import importlib.util
import pathlib
import tempfile
import unittest
from unittest.mock import patch
import sys

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import mag_core as m

class Validation(unittest.TestCase):
    def test_v4_valid(self):
        self.assertEqual(m.address_pair('192.168.254.231/24','192.168.254.254',4)['onlink'],False)
    def test_v4_broadcast(self):
        with self.assertRaises(m.MagError): m.address_pair('192.168.254.231/30','192.168.254.229',4)
    def test_network_address(self):
        with self.assertRaises(m.MagError): m.address_pair('192.168.254.228/30','192.168.254.229',4)
    def test_invalid_mask(self):
        with self.assertRaises(m.MagError): m.address_pair('192.168.1.2/33','192.168.1.1',4)
    def test_missing_cidr(self):
        with self.assertRaises(m.MagError): m.address_pair('192.168.1.2','192.168.1.1',4)
    def test_wrong_version(self):
        with self.assertRaises(m.MagError): m.address_pair('192.168.1.2/24','fe80::1',4)
    def test_offlink(self):
        with self.assertRaises(m.MagError): m.address_pair('192.0.2.1/32','192.0.2.254',4)
        self.assertTrue(m.address_pair('192.0.2.1/32','192.0.2.254',4,True)['onlink'])
    def test_v4_31(self):
        self.assertFalse(m.address_pair('192.0.2.0/31','192.0.2.1',4)['onlink'])
    def test_ipv6_linklocal_gateway(self):
        self.assertFalse(m.address_pair('2001:db8::2/64','fe80::1',6)['onlink'])
    def test_ipv6_scoped_rejected(self):
        with self.assertRaises(m.MagError): m.address_pair('2001:db8::2/64','fe80::1%eth0',6)
    def test_invalid_gateway(self):
        with self.assertRaises(m.MagError): m.address_pair('192.0.2.1/24','192.0.2.1',4)
    def test_dns(self):
        self.assertEqual(m.parse_dns(['1.1.1.1','8.8.8.8','1.1.1.1']),['1.1.1.1','8.8.8.8'])
        with self.assertRaises(m.MagError): m.parse_dns(['2606:4700:4700::1111'])
        with self.assertRaises(m.MagError): m.parse_dns(['1.1.1.1\nDNS=8.8.8.8'])
    def test_ports(self):
        self.assertEqual(m.parse_ports('52526,80 443 80'),[80,443,52526])
        self.assertEqual(m.parse_ports(''),[])
        for p in ['0','65536','80;echo test','80-90','-1']:
            with self.assertRaises(m.MagError): m.parse_ports(p)
    def test_interface(self):
        self.assertEqual(m.iface_name('ens18'),'ens18')
        for n in ['../etc','lo','x\n[Network]','a'*16]:
            with self.assertRaises(m.MagError): m.iface_name(n)
    def test_bad_state(self):
        with self.assertRaises(m.MagError): m.validate_net({'ipv6_enabled':False,'dns':['::1'],'interfaces':{}})
        s=copy.deepcopy(m.DEFAULT_STATE); s['interfaces']['eth0']={'ipv4':{'mode':'dhcp','address':'1.1.1.1'}}
        with self.assertRaises(m.MagError): m.validate_net(s)
    def test_transaction_id(self):
        with self.assertRaises(m.MagError): m.safe_token('../etc')

class Templates(unittest.TestCase):
    def test_initial_network(self):
        text=m.render_network(m.DEFAULT_STATE)
        self.assertIn('DHCP=ipv4',text); self.assertIn('IPv6AcceptRA=no',text)
        self.assertEqual(text.count('UseDNS=no'),3); self.assertIn('LinkLocalAddressing=no',text)
    def test_static_v4_and_v6(self):
        s=copy.deepcopy(m.DEFAULT_STATE); s['ipv6_enabled']=True
        s['interfaces']['ens18']={'ipv4':m.address_pair('192.0.2.1/32','192.0.2.254',4,True),'ipv6':m.address_pair('2001:db8::2/64','fe80::1',6)}
        text=m.render_network(s,'ens18')
        self.assertIn('Name=ens18',text); self.assertIn('DHCP=no',text); self.assertIn('GatewayOnLink=yes',text)
        self.assertIn('Address=2001:db8::2/64',text); self.assertIn('Destination=::/0',text)
    def test_ipv6_toggle_preserves_profile(self):
        s=copy.deepcopy(m.DEFAULT_STATE); s['interfaces']['eth0']={'ipv6':m.address_pair('2001:db8::2/64','fe80::1',6)}
        self.assertNotIn('2001:db8',m.render_network(s,'eth0')); s['ipv6_enabled']=True
        self.assertIn('2001:db8',m.render_network(s,'eth0'))
    def test_ipv6_auto(self):
        s=copy.deepcopy(m.DEFAULT_STATE); s['ipv6_enabled']=True
        self.assertIn('IPv6AcceptRA=yes',m.render_network(s))
    def test_dns(self):
        self.assertIn('DNS=1.1.1.1 8.8.8.8',m.render_dns(m.DEFAULT_STATE)); self.assertIn('FallbackDNS=\n',m.render_dns(m.DEFAULT_STATE))
    def test_firewall_defaults(self):
        for version in (4,6):
            r=m.render_fw(m.DEFAULT_FW,version)
            self.assertIn(':INPUT DROP',r); self.assertIn(':FORWARD DROP',r); self.assertIn(':OUTPUT ACCEPT',r)
            for port in [80,443,52526]: self.assertIn(f'--dport {port} -j ACCEPT',r)
            self.assertNotIn('--dport 22 -j ACCEPT',r); self.assertNotIn('-p udp -m udp --dport 443',r)
    def test_firewall_normalize(self):
        a=m.render_fw(m.DEFAULT_FW,4)
        self.assertEqual(m.normalized_rules(a),m.normalized_rules('# comment\n'+a.replace('[0:0]','[12:34]').replace('RELATED,ESTABLISHED','ESTABLISHED,RELATED')))
        self.assertNotEqual(m.normalized_rules(a),m.normalized_rules(a.replace(':INPUT DROP',':INPUT ACCEPT')))
    def test_ssh_modes(self):
        a=m.render_ssh(52526,False); b=m.render_ssh(52526,True)
        self.assertIn('PasswordAuthentication yes',a); self.assertIn('PubkeyAuthentication no',a)
        self.assertIn('PermitRootLogin no',b); self.assertIn('PasswordAuthentication no',b); self.assertIn('AuthenticationMethods publickey',b)
    def test_templates_match(self):
        expected={'templates/network/20-deb-mag-default.network':m.render_network(m.DEFAULT_STATE), 'templates/network/60-deb-mag.conf':m.render_dns(m.DEFAULT_STATE),'templates/system/90-deb-mag-ipv6.conf':m.render_ipv6(m.DEFAULT_STATE),'templates/firewall/rules.v4':m.render_fw(m.DEFAULT_FW,4),'templates/firewall/rules.v6':m.render_fw(m.DEFAULT_FW,6),'templates/ssh/00-deb-mag.conf':m.render_ssh(52526,False)}
        for p,t in expected.items(): self.assertEqual((ROOT/p).read_text(),t)

class Transactions(unittest.TestCase):
    def test_snapshot_restore(self):
        with tempfile.TemporaryDirectory() as d:
            base=pathlib.Path(d); f=base/'file'; f.write_text('old'); f.chmod(0o640)
            link=base/'link'; link.symlink_to('file'); missing=base/'new'
            with patch.object(m,'BACK',base/'back'):
                token=m.backup_files([f,link,missing],'test')
                f.write_text('new'); link.unlink(); link.write_text('changed'); missing.write_text('created')
                m.restore_files(token,m.metadata(token))
                self.assertEqual(f.read_text(),'old'); self.assertEqual(f.stat().st_mode&0o777,0o640)
                self.assertTrue(link.is_symlink()); self.assertFalse(missing.exists())
    def test_immediate_commit(self):
        with tempfile.TemporaryDirectory() as d:
            base=pathlib.Path(d); f=base/'file'; f.write_text('old')
            with patch.object(m,'BACK',base/'back'), patch.object(m,'real_system'), patch.object(m,'lock',return_value=__import__('contextlib').nullcontext()), patch.object(m,'run') as command, patch.object(m,'log'):
                m.apply_change('language',[f],lambda:f.write_text('new'))
                self.assertEqual(f.read_text(),'new')
                token=next((base/'back/transactions').iterdir()).name
                self.assertEqual(m.metadata(token)['state'],'confirmed')
                command.assert_not_called()
                self.assertFalse((base/'pending').exists())
    def test_application_failure_rolls_back(self):
        with tempfile.TemporaryDirectory() as d:
            base=pathlib.Path(d); f=base/'file'; f.write_text('old')
            def action():
                f.write_text('new'); raise m.MagError('apply failed')
            with patch.object(m,'BACK',base/'back'), patch.object(m,'real_system'), patch.object(m,'lock',return_value=__import__('contextlib').nullcontext()), patch.object(m,'log'):
                with self.assertRaises(m.MagError): m.apply_change('language',[f],action)
                self.assertEqual(f.read_text(),'old')
                token=next((base/'back/transactions').iterdir()).name
                self.assertEqual(m.metadata(token)['state'],'rolled-back')
    def test_precheck_failure_creates_no_backup(self):
        with tempfile.TemporaryDirectory() as d:
            base=pathlib.Path(d)
            with patch.object(m,'BACK',base/'back'), patch.object(m,'real_system'), patch.object(m,'lock',return_value=__import__('contextlib').nullcontext()), patch.object(m,'log'):
                action=__import__('unittest').mock.Mock()
                with self.assertRaises(m.MagError): m.apply_change('language',[],action,precheck=__import__('unittest').mock.Mock(side_effect=m.MagError('stale')))
                action.assert_not_called(); self.assertFalse((base/'back').exists())
    def test_rollback_failure_keeps_recovery_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            base=pathlib.Path(d); f=base/'file'; f.write_text('old')
            with patch.object(m,'BACK',base/'back'), patch.object(m,'real_system'), patch.object(m,'lock',return_value=__import__('contextlib').nullcontext()), patch.object(m,'activate_restored',side_effect=m.MagError('recovery failed')), patch.object(m,'log'):
                def action():
                    f.write_text('new'); raise m.MagError('apply failed')
                with self.assertRaisesRegex(m.MagError,'rollback failed'): m.apply_change('language',[f],action)
                token=next((base/'back/transactions').iterdir()).name
                self.assertEqual(m.metadata(token)['state'],'recovery-needed')
    def test_restore_with_number_and_one_confirmation(self):
        with tempfile.TemporaryDirectory() as d:
            base=pathlib.Path(d); f=base/'file'; f.write_text('old')
            with patch.object(m,'BACK',base/'back'), patch.object(m,'real_system'), patch.object(m,'lock',return_value=__import__('contextlib').nullcontext()), patch.object(m,'log'), patch.object(m,'ask',return_value='1'), patch.object(m,'yes',return_value=True) as yes:
                token=m.backup_files([f],'language'); m.state_tx(token,'confirmed'); f.write_text('new')
                m.restore_setting(); self.assertEqual(f.read_text(),'old'); yes.assert_called_once()
                self.assertEqual(len(list((base/'back/transactions').iterdir())),2)
    def test_reject_host_changes(self):
        with self.assertRaises(m.MagError): m.real_system()

class RC2(unittest.TestCase):
    def test_dhcp_noop(self):
        with patch.object(m,'network_ready',return_value=copy.deepcopy(m.DEFAULT_STATE)), patch.object(m,'choose_link',return_value='ens18'), patch.object(m,'output',return_value=''), patch.object(m,'ask',return_value='2'), patch.object(m,'apply_network') as apply, patch.object(m,'yes') as yes:
            m.ipv4_setting(); apply.assert_not_called(); yes.assert_not_called()
    def test_ipv4_new_profile_one_confirmation(self):
        s=copy.deepcopy(m.DEFAULT_STATE); s['interfaces']['ens18']={'ipv4':m.address_pair('192.0.2.1/24','192.0.2.254',4)}
        with patch.object(m,'network_ready',return_value=s), patch.object(m,'choose_link',return_value='ens18'), patch.object(m,'output',return_value=''), patch.object(m,'ask',return_value='2'), patch.object(m,'apply_network') as apply, patch.object(m,'yes',return_value=True) as yes:
            m.ipv4_setting(); yes.assert_called_once(); apply.assert_called_once()
    def test_static_address_and_gateway_verification(self):
        import json
        old=copy.deepcopy(m.DEFAULT_STATE); new=copy.deepcopy(old)
        new['interfaces']['ens18']={'ipv4':m.address_pair('192.0.2.1/24','192.0.2.254',4)}
        def output(*args,**kwargs):
            if args[0]=='cat': return '1'
            if 'addr' in args: return json.dumps([{'ifindex':2,'addr_info':[{'scope':'global','local':'192.0.2.1','prefixlen':24}]}])
            if 'route' in args: return json.dumps([{'gateway':'192.0.2.254'}])
            return ''
        with patch.object(m,'links',return_value=['ens18']), patch.object(m,'output',side_effect=output), patch.object(m.time,'sleep') as sleep:
            m.check_network_addresses(old,new); sleep.assert_not_called()
    def test_disconnected_link_does_not_require_address(self):
        old=copy.deepcopy(m.DEFAULT_STATE); new=copy.deepcopy(old)
        new['interfaces']['ens18']={'ipv4':m.address_pair('192.0.2.1/24','192.0.2.254',4)}
        with patch.object(m,'links',return_value=['ens18']), patch.object(m,'output',return_value='0') as output:
            m.check_network_addresses(old,new); output.assert_called_once_with('cat','/sys/class/net/ens18/carrier')
    def test_filter_does_not_flush_docker(self):
        text=m.render_fw(m.DEFAULT_FW,4).replace(':OUTPUT ACCEPT [0:0]',':OUTPUT ACCEPT [0:0]\n:DOCKER-USER - [0:0]\n-A FORWARD -j DOCKER-USER')
        with patch.object(m,'run') as run:
            m.apply_input('iptables-nft-restore',text)
            args,kw=run.call_args
            self.assertIn('--noflush',args); self.assertIn('-F INPUT',kw['data']); self.assertNotIn('DOCKER',kw['data']); self.assertNotIn('FORWARD',kw['data'])
    def test_default_does_not_match_docker_links(self):
        self.assertIn('Kind=!bridge veth vxlan macvlan ipvlan',m.render_network(m.DEFAULT_STATE))
        with patch.object(m,'output',return_value='[{"ifname":"ens18","link_type":"ether"},{"ifname":"docker0","link_type":"ether","linkinfo":{"info_kind":"bridge"}},{"ifname":"veth123","link_type":"ether","linkinfo":{"info_kind":"veth"}}]'):
            self.assertEqual(m.links(),['ens18'])
    def test_docker_repo_scoped_key(self):
        self.assertIn('Suites: trixie',m.docker_source_text()); self.assertIn('Signed-By: /etc/apt/keyrings/deb-mag-docker.asc',m.docker_source_text()); self.assertNotIn('Trusted:',m.docker_source_text())
    def test_docker_conflicts_no_apt(self):
        with patch.object(m,'real_system'), patch.object(m,'installed_package',side_effect=lambda n:n=='docker.io'), patch.object(m,'apt_action') as apt:
            with self.assertRaisesRegex(m.MagError,'Conflicting'): m.docker_install()
            apt.assert_not_called()
    def test_docker_uninstall_default_preserves(self):
        with patch.object(m,'real_system'), patch.object(m,'lock',return_value=__import__('contextlib').nullcontext()), patch.object(m,'installed_package',side_effect=[True]+[False]*5+[False]), patch.object(m,'ask',return_value='1'), patch.object(m,'yes',return_value=True) as yes, patch.object(m,'removal_plan'), patch.object(m,'apt_action') as apt, patch.object(m.shutil,'rmtree') as rm, patch.object(m,'log'):
            m.docker_uninstall(); yes.assert_called_once(); apt.assert_called_once_with('-y','remove','docker-ce'); rm.assert_not_called()
    def test_docker_uninstall_decline(self):
        with patch.object(m,'real_system'), patch.object(m,'installed_package',return_value=True), patch.object(m,'ask',return_value='1'), patch.object(m,'yes',return_value=False), patch.object(m,'removal_plan'), patch.object(m,'apt_action') as apt:
            m.docker_uninstall(); apt.assert_not_called()
    def test_docker_remove_plan_blocks_extras(self):
        from types import SimpleNamespace
        with patch.object(m,'run',return_value=SimpleNamespace(stdout='Remv docker-ce [1]\nRemv other [2]\n')):
            with self.assertRaisesRegex(m.MagError,'other'): m.removal_plan(['docker-ce'])
    def test_password_uses_passwd_interactive(self):
        from types import SimpleNamespace
        with patch.object(m,'real_system'), patch.object(m,'ask',return_value='root'), patch.object(m.pwd,'getpwnam',return_value=SimpleNamespace(pw_name='root',pw_shell='/bin/bash')), patch.object(m,'lock',return_value=__import__('contextlib').nullcontext()), patch.object(m.subprocess,'run',return_value=SimpleNamespace(returncode=0)) as run, patch.object(m,'log'):
            m.password_setting(); run.assert_called_once_with(['/usr/bin/passwd','--','root'])
    def test_menu_commands_present(self):
        menu=m.read_json(m.MENU)
        names=[c['name'] for group in menu['groups'] for c in group['commands']]
        self.assertEqual(len(names),30); self.assertEqual(len(set(names)),30)
        self.assertEqual(set(names),set(m.COMMANDS)|{'deb-mag-version'})
        for name in names: self.assertTrue((ROOT/'scripts'/name).is_file())
    def test_firstboot_generator(self):
        import re, subprocess
        script=(ROOT.parent/'system/firstboot.sh').read_text()
        program=script.split("<<'PASSWORD'\n",1)[1].split('\nPASSWORD',1)[0]
        for _ in range(12):
            password=subprocess.check_output([sys.executable,'-c',program],text=True).strip()
            self.assertEqual(len(password),24)
            self.assertRegex(password,r'^(?:[A-HJ-NP-Za-hj-km-np-z2-9]{4}-){4}[!@#$%]{4}$')
        self.assertIn(r'\033[1;31mWARNING:',script)
        self.assertIn('Hidden after login or reboot.',script)

if __name__=='__main__': unittest.main(verbosity=2)
