#!/usr/bin/env python3
"""Version-specific, fail-closed patch of the accepted FINAL payload."""
import ast
import re

OLD_TITLE = 'Debian 13.8 Server | v06.12.2026'
TITLE = 'Debian 13.8 Server | v12.12.2026'

def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f'Unexpected source count: {old[:120]!r}')
    return text.replace(old, new, 1)

def function_region(text, name):
    hits = list(re.finditer(r'^def '+name+r'\(', text, re.M))
    start = hits[-1].start()
    end = re.search(r'^def |^# --------|^COMMANDS\s*=', text[hits[-1].end():], re.M)
    return start, hits[-1].end()+end.start() if end else len(text)

def edit_function(text, name, fn):
    a,b = function_region(text,name)
    return text[:a]+fn(text[a:b])+text[b:]

SERVICE = '''def ssh_enable_service():
    real_system()
    if good('systemctl','is-active','--quiet','ssh.service'):
        say('SSH already running.','SSH уже работает.'); return
    user=ask('Existing sudo user','Существующий sudo-пользователь')
    u=local_user(user)
    if grp.getgrnam('sudo').gr_gid not in os.getgrouplist(user,u.pw_gid):
        raise MagError('User must belong to sudo')
    key=P(u.pw_dir)/'.ssh/authorized_keys'
    if not good('runuser','-u',user,'--','ssh-keygen','-l','-f',key):
        raise MagError('Add a valid public SSH key first')
    for who in ('root',user):
        v=ssh_effective(who)
        if any(v.get(k)!=val for k,val in {'permitrootlogin':'no','passwordauthentication':'no','pubkeyauthentication':'yes','kbdinteractiveauthentication':'no'}.items()):
            raise MagError('Expected root denied and public key authentication only')
    ports=ssh_ports()
    if len(ports)!=1: raise MagError('Expected exactly one SSH port')
    port=ports[0]; profile=load_fw()
    def covers(r):
        bounds=list(map(int,r['port'].split(':')))
        return r['protocol']=='tcp' and bounds[0]<=port<=bounds[-1]
    if port not in profile['tcp'] and not any(covers(r) for r in profile.get('rules',[])):
        raise MagError('Allow the SSH port/source in firewall-setting first')
    check_firewall_live(4,profile); check_firewall_live(6,profile)
    run('sshd','-t')
    say('Keep console access and test a new SSH session.','Сохраните доступ к консоли и проверьте новое SSH-подключение.','warning')
    if not yes('Enable and start SSH?','Включить SSH и автозапуск?'): return
    with lock():
        if load_fw()!=profile or ssh_ports()!=ports: raise MagError('Configuration changed; reopen menu')
        run('systemctl','disable','--now','ssh.socket')
        try:
            run('systemctl','enable','--now','ssh.service')
            verify_ssh_listener(port)
        except BaseException:
            run('systemctl','disable','--now','ssh.service')
            raise
    say('[OK] SSH enabled. Test your key now.','[OK] SSH включён. Проверьте вход по ключу.','success')

def ssh_disable_service():
    real_system()
    if not yes('Stop SSH and disable autostart?','Остановить SSH и отключить автозапуск?'): return
    with lock():
        run('systemctl','disable','--now','ssh.socket')
        run('systemctl','disable','--now','ssh.service')
    say('[OK] SSH stopped. Close the port in firewall-setting if needed.','[OK] SSH остановлен. При необходимости закройте порт в firewall-setting.','success')

'''

def patch_core(t):
    t=once(t,"DEFAULT_FW = {'tcp': [80, 443, 52526], 'udp': []}","DEFAULT_FW = {'tcp': [], 'udp': []}")
    # sshd -T/-t need a runtime directory even before ssh.service has started.
    t=once(t,"def run(*args, data=None, check=True, timeout=30, display=False):\n",
        "def run(*args, data=None, check=True, timeout=30, display=False):\n"
        "    if args and args[0]=='sshd' and os.geteuid()==0:\n"
        "        P('/run/sshd').mkdir(mode=0o755,exist_ok=True)\n")
    def apply(s):
        s=once(s,"old_port=int(current['port']); port_changed=port!=old_port",
            "old_port=int(current['port']); active=good('systemctl','is-active','--quiet','ssh.service'); port_changed=port!=old_port and active")
        s=once(s,"    if v['passwordauthentication']==v['pubkeyauthentication']=='no':",
            "    if v['permitrootlogin']!='no': raise MagError('Root SSH is disabled by policy')\n"
            "    if v['passwordauthentication']==v['pubkeyauthentication']=='no':")
        s=once(s,"        run('systemctl','reload','ssh.service')\n        verify_ssh_listener(port)",
            "        if active:\n            run('systemctl','reload','ssh.service')\n            verify_ssh_listener(port)")
        s=once(s,"        if SSHFILE.read_text()!=old: raise MagError('SSH configuration changed')",
            "        if SSHFILE.read_text()!=old or active!=good('systemctl','is-active','--quiet','ssh.service'): raise MagError('SSH state changed')")
        return s
    t=edit_function(t,'ssh_apply',apply)
    t=edit_function(t,'root_ssh_setting',lambda s:
        "def root_ssh_setting():\n    real_system(); field('Root SSH',ssh_values().get('permitrootlogin'))\n"
        "    say('Root SSH is disabled by policy.','Доступ root по SSH запрещён политикой.')\n\n")
    def menu(s):
        s=once(s,"    for k in ('port','permitrootlogin','passwordauthentication','pubkeyauthentication'): field(k,v[k])",
            "    field('SSH service', 'ACTIVE' if good('systemctl','is-active','--quiet','ssh.service') else 'DISABLED / STOPPED')\n"
            "    field('Autostart', output('systemctl','is-enabled','ssh.service') or 'disabled')\n"
            "    for k in ('port','permitrootlogin','passwordauthentication','pubkeyauthentication'): field(k,v[k])")
        s=once(s,"('Restart SSH','Перезапустить SSH')])",
            "('Restart SSH','Перезапустить SSH'),('Enable and start SSH','Включить SSH и автозапуск'),('Stop and disable SSH','Остановить и отключить SSH')])")
        s=once(s,"    elif c==9 and yes('Restart SSH?','Перезапустить SSH?'): run('sshd','-t'); run('systemctl','restart','ssh.service')",
            "    elif c==9 and yes('Restart SSH?','Перезапустить SSH?'):\n"
            "        if not good('systemctl','is-active','--quiet','ssh.service'): raise MagError('Use Enable and start SSH first')\n"
            "        run('sshd','-t'); run('systemctl','restart','ssh.service')\n"
            "    elif c==10: ssh_enable_service()\n    elif c==11: ssh_disable_service()")
        return SERVICE+s
    t=edit_function(t,'ssh_setting',menu)
    # Rollback / restore must not accidentally start a deliberately inactive service.
    def restored(s):
        s=once(s,"        run('systemctl','reload','ssh.service')\n        for port in ssh_ports(): verify_ssh_listener(port)",
            "        if ssh_effective('root').get('permitrootlogin')!='no': raise MagError('Root SSH is disabled by policy')\n"
            "        if good('systemctl','is-active','--quiet','ssh.service'):\n"
            "            run('systemctl','reload','ssh.service')\n            for port in ssh_ports(): verify_ssh_listener(port)")
        s=once(s,"        run('systemctl','reload','ssh.service')\n    elif kind=='hostname'",
            "        if ssh_effective('root').get('permitrootlogin')!='no': raise MagError('Root SSH is disabled by policy')\n"
            "        if good('systemctl','is-active','--quiet','ssh.service'): run('systemctl','reload','ssh.service')\n    elif kind=='hostname'")
        return s
    t=edit_function(t,'activate_restored',restored)
    t=edit_function(t,'manual_restore',lambda s: once(s,
        "if good('systemctl','is-active','--quiet','ssh.socket') or not good('systemctl','is-active','--quiet','ssh.service'): raise MagError('Expected active ssh.service')",
        "if good('systemctl','is-active','--quiet','ssh.socket'): raise MagError('SSH socket activation is not supported')"))
    t=edit_function(t,'manual_plan',lambda s: once(s,
        "        if not entries[SSHFILE].startswith(b'# Managed by deb-mag\n'): raise MagError('Unmanaged archived SSH config')".replace("\n","\\n"),
        "        if not entries[SSHFILE].startswith(b'# Managed by deb-mag\\n'): raise MagError('Unmanaged archived SSH config')\n"
        "        if not re.search(rb'(?mi)^PermitRootLogin[ \\t]+no[ \\t]*$',entries[SSHFILE]): raise MagError('Archived root SSH access is forbidden')"))
    t=edit_function(t,'check',lambda s: once(s,
        "('SSH service',good('systemctl','is-active','--quiet','ssh.service'))",
        "('SSH active or intentionally disabled',good('systemctl','is-active','--quiet','ssh.service') or (not good('systemctl','is-enabled','--quiet','ssh.service') and not good('systemctl','is-active','--quiet','ssh.socket')))"))
    ast.parse(t)
    return t

TEXTS = (
    'isolinux/isolinux.cfg', 'boot/grub/grub.cfg',
    'deb-base/payload/deb-mag/VERSION', 'deb-base/payload/system/firstboot.sh',
    'deb-base/payload/system/configure.sh', 'deb-base/late.sh',
    'deb-base/final-validation.sh', 'deb-base/payload/deb-mag/mag_core.py',
    'deb-base/payload/deb-mag/config/config.conf',
    'deb-base/payload/deb-mag/config/firewall.json',
    'deb-base/payload/deb-mag/templates/firewall/rules.v4',
    'deb-base/payload/deb-mag/templates/firewall/rules.v6',
    'deb-base/payload/deb-mag/templates/ssh/00-deb-mag.conf',
)

def change_text(path,data):
    t=data.decode('utf-8')
    if OLD_TITLE in t:
        t=t.replace(OLD_TITLE,TITLE)
    if path.endswith('/firstboot.sh'):
        t=once(t,"parts = [''.join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4)]\nparts.append(''.join(secrets.choice(special) for _ in range(4)))",
            "parts = [''.join(secrets.choice(alphabet) for _ in range(5)), ''.join(secrets.choice(special) for _ in range(5))]")
        t=once(t,'SSH port: 52526','SSH: DISABLED (configure via deb-mag-help)')
    elif path.endswith('/system/configure.sh'):
        t=once(t,'systemctl enable ssh.service','systemctl disable ssh.service')
    elif path.endswith('/final-validation.sh'):
        t=once(t,'for unit in fail2ban.service unattended-upgrades.service apt-daily.timer apt-daily-upgrade.timer; do',
            'for unit in fail2ban.service unattended-upgrades.service apt-daily.timer apt-daily-upgrade.timer ssh.service ssh.socket; do')
        t=once(t,"logger -t deb-base 'RELEASE FINAL VALIDATION OK'",
            """grep -qx 'PermitRootLogin no' /target/etc/ssh/sshd_config.d/00-deb-mag.conf || fail 'root SSH enabled'
grep -qx 'PasswordAuthentication no' /target/etc/ssh/sshd_config.d/00-deb-mag.conf || fail 'SSH password enabled'
for rules in /target/etc/iptables/rules.v4 /target/etc/iptables/rules.v6; do
    if grep -Eq -- '--dport (80|443|52526) -j ACCEPT' "$rules"; then fail 'unexpected inbound TCP port'; fi
done
logger -t deb-base 'RELEASE FINAL VALIDATION OK'""")
    elif path.endswith('/mag_core.py'):
        t=patch_core(t)
    elif path.endswith('/config/config.conf'):
        for old,new in (('SSH_ROOT_LOGIN=yes','SSH_ROOT_LOGIN=no'),('SSH_PASSWORD_AUTH=yes','SSH_PASSWORD_AUTH=no'),('SSH_PUBKEY_AUTH=no','SSH_PUBKEY_AUTH=yes'),('FIREWALL_TCP_PORTS=80,443,52526','FIREWALL_TCP_PORTS=')):
            t=once(t,old,new)
    elif path.endswith('/config/firewall.json'):
        import json
        if json.loads(t)!={'tcp':[80,443,52526],'udp':[]}: raise ValueError('Unexpected firewall profile')
        t='{\n  "tcp": [],\n  "udp": []\n}\n'
    elif path.endswith(('/rules.v4','/rules.v6')):
        for port in (80,443,52526):
            t=once(t,f'-A INPUT -p tcp -m tcp --dport {port} -j ACCEPT\n','')
    elif path.endswith('/00-deb-mag.conf'):
        for old,new in (('PermitRootLogin yes','PermitRootLogin no'),('PasswordAuthentication yes','PasswordAuthentication no'),('PubkeyAuthentication no','PubkeyAuthentication yes'),('AuthenticationMethods password','AuthenticationMethods publickey')):
            t=once(t,old,new)
    return t.encode('utf-8')
