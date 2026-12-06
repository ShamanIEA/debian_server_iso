"""Offline regression tests for display and journal bounds; no real commands."""
import contextlib
import io
import json
import re
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import mag_core as m

ANSI = re.compile(r'\x1b\[\d+m')

class DisplayTests(unittest.TestCase):
    def test_rules(self):
        raw='-P INPUT DROP\n-P FORWARD ACCEPT\n-A POSTROUTING -s 172.17.0.0/16 -o eth0 -p tcp -m tcp --dport 50000:50010 -j MASQUERADE\n-A INPUT -m comment --comment "-j DROP --dport 123" -j ACCEPT\n-N DOCKER-USER\n'
        self.assertEqual(m.fw_rule_color(raw,False),raw)
        colored=m.fw_rule_color(raw,True)
        self.assertEqual(ANSI.sub('',colored),raw)
        for code, token in [(96,'INPUT'),(91,'DROP'),(92,'ACCEPT'),(96,'POSTROUTING'),(33,'172.17.0.0/16'),(95,'eth0'),(94,'tcp'),(93,'50000:50010'),(95,'MASQUERADE'),(96,'DOCKER-USER')]:
            self.assertIn(f'\x1b[{code}m{token}\x1b[0m',colored)
        self.assertIn('"-j DROP --dport 123"',colored)
    def test_profile(self):
        s={'tcp':[80,443,52526],'udp':[],'rules':[m.make_rule('tcp','5432',4,'192.168.254.245/32','ens18')],'forward_policy':'DROP'}
        text=m.fw_profile_color(s,True)
        self.assertEqual(json.loads(ANSI.sub('',text)),s)
        self.assertEqual(m.fw_profile_color(s,False),m.json_text(s))
        self.assertIn('\x1b[93m52526\x1b[0m',text)
        self.assertIn('\x1b[91m"DROP"\x1b[0m',text)
    def test_auto(self):
        for tty,term,no,expected in [(True,'xterm-256color','',True),(False,'xterm','',False),(True,'dumb','',False),(True,'xterm','1',False)]:
            with patch.object(m.sys.stdout,'isatty',return_value=tty),patch.dict(m.os.environ,{'TERM':term,'NO_COLOR':no}):
                self.assertEqual(m.color_enabled(),expected)
                self.assertEqual(m.paint('a',92), '\x1b[92ma\x1b[0m' if expected else 'a')
    def test_systemd_environment(self):
        for enabled in (True,False):
            with patch.object(m,'color_enabled',return_value=enabled),patch.object(m.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='',stderr='')) as run:
                m.run('systemctl','status','ssh.service',display=True)
                self.assertEqual(run.call_args.kwargs['env']['SYSTEMD_COLORS'],str(int(enabled)))
                m.run('systemctl','is-active','ssh.service')
                self.assertEqual(run.call_args.kwargs['env'].get('SYSTEMD_COLORS'),m.os.environ.get('SYSTEMD_COLORS'))
    def test_forwarding(self):
        self.assertEqual(m.fw_forwarding_color('1',True),'\x1b[92mENABLED (1)\x1b[0m')
        self.assertEqual(m.fw_forwarding_color('0',True),'\x1b[90mDISABLED (0)\x1b[0m')
        self.assertEqual(m.fw_forwarding_color('',False),'UNKNOWN')
    def test_fw_view_sections(self):
        with patch.object(m,'real_system'),patch.object(m,'load_fw',return_value={'tcp':[80],'udp':[]}),patch.object(m,'output',return_value='0'),patch.object(m,'select_menu',return_value=12),patch.object(m,'run',return_value=SimpleNamespace(stdout='-P INPUT DROP\n')) as run,contextlib.redirect_stdout(io.StringIO()) as out:
            m.firewall_setting()
            self.assertEqual(run.call_count,4)
            for title in ('IPv4 FILTER','IPv4 NAT','IPv6 FILTER','IPv6 NAT'): self.assertIn(title,out.getvalue())
            self.assertNotIn('\x1b',out.getvalue())

class JournalTests(unittest.TestCase):
    def simulate(self, choice,size,days,approve=True):
        writes=[]; commands=[]
        def apply(kind,paths,action): action()
        with patch.object(m,'real_system'),patch.object(m,'select_menu',return_value=choice),patch.object(m,'ask',side_effect=[size,days]),patch.object(m,'say'),patch.object(m,'yes',return_value=approve),patch.object(m,'lock',contextlib.nullcontext),patch.object(m,'apply_change',side_effect=apply),patch.object(m,'atomic',side_effect=lambda *a:writes.append(a)),patch.object(m,'run',side_effect=lambda *a,**kw:(commands.append(a) or SimpleNamespace(stdout=''))),contextlib.redirect_stdout(io.StringIO()):
            m.log_setting()
        return writes,commands
    def test_save_10(self):
        w,c=self.simulate(4,'10','30'); self.assertIn('SystemMaxUse=10M',w[0][1]); self.assertEqual(c,[('systemctl','restart','systemd-journald.service')])
    def test_vacuum_10(self):
        w,c=self.simulate(5,'10','30'); self.assertFalse(w); self.assertEqual(c,[('journalctl','--rotate','--vacuum-size=10M','--vacuum-time=30d')])
    def test_bounds(self):
        for size,days in [('1','1'),('16384','3650')]: self.assertTrue(self.simulate(4,size,days)[0])
        for size,days in [('0','30'),('16385','30'),('1','0'),('1','3651'),('foo','30')]:
            with self.assertRaises(m.MagError): self.simulate(4,size,days)
    def test_cancel(self):
        self.assertEqual(self.simulate(4,'10','30',False),([],[])); self.assertEqual(self.simulate(5,'10','30',False),([],[]))
if __name__=='__main__': unittest.main()
