"""Offline regression tests; never invoke real system/network commands."""
import contextlib
import copy
import pathlib
import re
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import mag_core as m

class SSHTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        base=pathlib.Path(self.temp.name)
        self.events=[]; self.listening=52526; self.fail_port=None; self.fail_final=False; self.approvals=0
        self.profile={'tcp':[80,443,52526],'udp':[59210], 'rules':[m.make_rule('tcp','52526',4,'192.168.254.0/24','ens18')], 'forward_policy':'ACCEPT'}
        self.live={v:m.render_fw(self.profile,v) for v in (4,6)}
        self.live[4]=self.live[4].replace('COMMIT', ':DOCKER-USER - [0:0]\n-A FORWARD -j DOCKER-USER\nCOMMIT')
        self.live[6]=self.live[6].replace('COMMIT', ':DOCKER-USER - [0:0]\n-A FORWARD -j DOCKER-USER\nCOMMIT')
        self.stack=contextlib.ExitStack(); self.addCleanup(self.stack.close)
        for k in ('SSHFILE','FW','V4FILE','V6FILE','BACK','LOG'):
            self.stack.enter_context(patch.object(m,k,base/k))
        m.atomic(m.SSHFILE,m.render_ssh(52526,False),0o600)
        m.atomic(m.FW,m.json_text(self.profile),0o600)
        for v,p in ((4,m.V4FILE),(6,m.V6FILE)): m.atomic(p,m.render_fw(self.profile,v),0o600)
        for k,f in dict(real_system=lambda:None, lock=contextlib.nullcontext, say=lambda *a,**kw:None, yes=self.yes, run=self.fake_run, ssh_effective=self.effective, apply_input=self.apply_input, verify_ssh_listener=self.verify_listener).items():
            self.stack.enter_context(patch.object(m,k,f))
    def yes(self,*a): self.approvals+=1; return True
    def effective(self,user):
        return {k.lower():v for k,v in (line.split(None,1) for line in m.SSHFILE.read_text().splitlines() if not line.startswith('#'))}
    def fake_run(self,*args,**kw):
        a=list(map(str,args)); stdout=''; rc=0
        if a[:2] in (['iptables','--version'],['ip6tables','--version']): stdout='iptables v1.8 (nf_tables)'
        elif a[0] in ('iptables-nft-save','ip6tables-nft-save'): stdout=self.live[6 if a[0].startswith('ip6') else 4]
        elif a[:2]==['sshd','-T']: stdout='port '+self.effective('root')['port']+'\n'
        elif a==['sshd','-t']: pass
        elif a[:3]==['systemctl','is-active','--quiet']: rc=int(a[-1]!='ssh.service')
        elif a[:2]==['ss','-H']: stdout='LISTEN' if int(a[-1][1:])==self.listening else ''
        elif a==['systemctl','reload','ssh.service']:
            self.listening=int(self.effective('root')['port']); self.events.append(('reload',self.listening))
        elif a[0] in ('iptables-nft','ip6tables-nft') and '-P' in a:
            v=6 if a[0].startswith('ip6') else 4; self.live[v]=re.sub(r':FORWARD (DROP|ACCEPT)',':FORWARD '+a[-1],self.live[v])
        else: raise AssertionError(a)
        return SimpleNamespace(stdout=stdout,stderr='',returncode=rc)
    def apply_input(self,binary,text,check_only=False):
        if check_only: return
        v=6 if binary.startswith('ip6') else 4
        ports=[int(x) for x in re.findall(r'^-A INPUT -p tcp -m tcp --dport (\d+) -j ACCEPT$',text,re.M)]
        self.events.append(('input',v,ports))
        if self.fail_final and self.listening==22 and 52526 not in ports and v==6:
            self.fail_final=False; raise m.MagError('simulated final IPv6 failure')
        prior=self.live[v].splitlines(); new=m.input_rules(text)
        self.live[v]='\n'.join([x for x in prior if not x.startswith((':INPUT ','-A INPUT ','COMMIT'))]+new+['COMMIT',''])
    def verify_listener(self,port):
        self.events.append(('verify',port))
        if self.fail_port==port: raise m.MagError('simulated listener failure')
        self.assertEqual(self.listening,port)
    def assert_profile(self,expected):
        self.assertEqual(m.load_fw(),expected)
        for v in (4,6):
            m.check_firewall_live(v,expected)
            self.assertIn('-A FORWARD -j DOCKER-USER',self.live[v])
    def test_roundtrip(self):
        m.ssh_apply({'port':'22'})
        expected=copy.deepcopy(self.profile); expected['tcp']=[22,80,443]
        self.assert_profile(expected); self.assertEqual(self.approvals,1)
        self.assertLess(self.events.index(('input',6,[22,80,443,52526])),self.events.index(('reload',22)))
        self.assertLess(self.events.index(('verify',22)),self.events.index(('input',4,[22,80,443])))
        m.ssh_apply({'port':'52526'}); self.assert_profile(self.profile); self.assertEqual(self.listening,52526)
    def test_listener_failure_rollback(self):
        self.fail_port=22
        with self.assertRaisesRegex(m.MagError,'simulated listener'): m.ssh_apply({'port':'22'})
        self.assert_profile(self.profile); self.assertEqual(self.listening,52526)
        tx=next((m.BACK/'transactions').iterdir()); self.assertEqual(m.metadata(tx.name)['state'],'rolled-back')
    def test_partial_final_failure_rollback(self):
        self.fail_final=True
        with self.assertRaisesRegex(m.MagError,'simulated final'): m.ssh_apply({'port':'22'})
        self.assert_profile(self.profile); self.assertEqual(self.listening,52526)
    def test_manual_restore(self):
        m.ssh_apply({'port':'22'})
        tx=next((m.BACK/'transactions').iterdir()); meta=m.metadata(tx.name)
        self.assertEqual(meta['kind'],'ssh-firewall')
        self.assertEqual(len(meta['entries']),4)
        with patch.object(m,'ask',return_value='1'): m.restore_setting()
        self.assert_profile(self.profile); self.assertEqual(self.listening,52526)
    def test_auth_only_does_not_change_firewall(self):
        m.ssh_apply({'pubkeyauthentication':'yes'})
        self.assert_profile(self.profile); self.assertFalse(any(e[0]=='input' for e in self.events))
    def test_declined_no_changes(self):
        with patch.object(m,'yes',return_value=False): m.ssh_apply({'port':'22'})
        self.assert_profile(self.profile); self.assertEqual(self.events,[])
    def test_invalid_port(self):
        with self.assertRaises(m.MagError): m.ssh_apply({'port':'65536'})
        self.assertEqual(self.events,[])
    def test_profile_preserves_scoped_and_udp(self):
        p=copy.deepcopy(self.profile); p['tcp']=[80,443]
        i,f=m.ssh_port_profiles(p,52526,22)
        self.assertEqual(i,f); self.assertNotIn(52526,i['tcp']); self.assertEqual(f['rules'],p['rules']); self.assertEqual(f['udp'],p['udp'])

if __name__=='__main__': unittest.main(verbosity=2)
