#!/usr/bin/env python3
"""deb-mag 1.0.0-dev.4. Standard library only; mutators require installed Debian VM."""
from __future__ import annotations
import contextlib
import copy
import fcntl
import ipaddress
import json
import os
import pathlib
import pwd
import grp
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

P = pathlib.Path
HOME = P(__file__).resolve().parent
CONFIG = HOME / 'config'
MENU = CONFIG / 'menu.conf'
NET = CONFIG / 'network.json'
FW = CONFIG / 'firewall.json'
BACK = HOME / 'backup'
LOG = HOME / 'log'
INSTALLED = P('/usr/local/sbin/deb-mag')
NETDIR = P('/etc/systemd/network')
DEFAULT_NET = NETDIR / '20-deb-mag-default.network'
DNSFILE = P('/etc/systemd/resolved.conf.d/60-deb-mag.conf')
IPV6FILE = P('/etc/sysctl.d/90-deb-mag-ipv6.conf')
SSHFILE = P('/etc/ssh/sshd_config.d/00-deb-mag.conf')
V4FILE = P('/etc/iptables/rules.v4')
V6FILE = P('/etc/iptables/rules.v6')
SWAPFILE = P('/swapfile-deb-mag')
FSTAB = P('/etc/fstab')
SWAPLINE = '/swapfile-deb-mag none swap sw 0 0 # deb-mag'
DEFAULT_STATE = {'ipv6_enabled': False, 'dns': ['1.1.1.1', '8.8.8.8'], 'interfaces': {}}
DEFAULT_FW = {'tcp': [80, 443, 52526], 'udp': []}
os.umask(0o077)

class MagError(Exception): pass

def read_json(path):
    return json.loads(P(path).read_text(encoding='utf-8'))

def json_text(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + '\n'

def lang():
    try: return 'ru' if read_json(MENU)['language'] == 'ru' else 'en'
    except (OSError, ValueError, KeyError): return 'en'

def tr(en, ru): return ru if lang() == 'ru' else en

def color_enabled():
    return sys.stdout.isatty() and os.environ.get('TERM', '') not in ('', 'dumb') and not os.environ.get('NO_COLOR')

def paint(text, code, enabled=None):
    if enabled is None: enabled=color_enabled()
    return f'\033[{code}m{text}\033[0m' if enabled else str(text)

def say(en, ru=None, color='description'):
    text = tr(en, ru) if ru is not None else en
    try: code = read_json(MENU)['colors'][color]
    except (OSError, ValueError, KeyError): code = 37
    if color_enabled() and code in (*range(30,38), *range(90,98)):
        print(f'\033[{code}m{text}\033[0m', flush=True)
    else: print(text, flush=True)

def heading(en, ru):
    print('-' * 64); say(en, ru, 'header'); print('-' * 64)

def ask(en, ru, default=None):
    label = tr(en, ru)
    try: value = input(label + (f' [{default}]' if default is not None else '') + ': ').strip()
    except EOFError: raise MagError(tr('Input cancelled', 'Ввод отменён'))
    return value if value or default is None else str(default)

def yes(en, ru):
    return ask(en + ' [y/N]', ru + ' [y/N]', 'n').lower() in ('y','yes','д','да')

def run(*args, data=None, check=True, timeout=30, display=False):
    if args and args[0]=='docker': args=('docker','--host','unix:///var/run/docker.sock',*args[1:])
    env={**os.environ, 'LC_ALL':'C', 'PATH':'/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin','DOCKER_CONTEXT':''}
    if display and args and args[0] in ('systemctl','journalctl'):
        env['SYSTEMD_COLORS']='1' if color_enabled() else '0'
    try:
        p = subprocess.run([str(x) for x in args], input=data, text=True, capture_output=True,
                           timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        if check: raise MagError(f'{args[0]}: {e}') from e
        return None
    if check and p.returncode:
        detail = (p.stderr or p.stdout).strip()[-1000:]
        raise MagError(f'{args[0]} exited {p.returncode}: {detail}')
    return p

def output(*args, timeout=10):
    p = run(*args, check=False, timeout=timeout)
    return p.stdout.strip() if p and p.returncode == 0 else ''

def good(*args, timeout=10):
    p = run(*args, check=False, timeout=timeout)
    return bool(p and p.returncode == 0)

def field(label, value): print(f'{label:<22}: {value if value is not None and value != "" else "N/A"}')

def log(msg):
    # Never pass user input, credentials or command output to this function.
    try:
        LOG.mkdir(mode=0o700, exist_ok=True)
        f = LOG / 'management.log'
        if f.exists() and f.stat().st_size >= 10 * 1024**2:
            for i in range(4,0,-1):
                old = LOG / f'management.log.{i}'
                if old.exists(): os.replace(old, LOG / f'management.log.{i+1}')
            os.replace(f, LOG / 'management.log.1')
        fd = os.open(f, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'a') as h: h.write(f'{datetime.now(timezone.utc).isoformat()} | {msg}\n')
    except OSError: pass

def atomic(path, content, mode=0o644):
    path = P(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.deb-mag-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(content.encode() if isinstance(content,str) else content)
            f.flush(); os.fchmod(f.fileno(), mode); os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def real_system():
    if os.geteuid() != 0: raise MagError(tr('Run with sudo or as root.', 'Запустите от root или через sudo.'))
    if HOME != INSTALLED or not P('/run/systemd/system').is_dir() or output('cat','/proc/1/comm') != 'systemd' or good('systemd-detect-virt','--container'):
        raise MagError(tr('Changes are allowed only on installed Debian, not in builder/test containers.', 'Изменения разрешены только на установленном Debian, не в сборочном контейнере.'))
    osrelease = P('/etc/os-release').read_text()
    if not re.search(r'^ID=debian$', osrelease, re.M) or not re.search(r'^VERSION_ID="?13"?$', osrelease, re.M):
        raise MagError('Expected Debian 13')
    # A writable program/config directory would let other users execute code as root.
    for path in (HOME, HOME/'scripts', CONFIG, BACK, LOG, P(__file__)):
        s = path.stat()
        if s.st_uid != 0 or s.st_mode & 0o022:
            raise MagError(f'Unsafe owner/permissions: {path}')

@contextlib.contextmanager
def lock():
    fd = os.open('/run/lock/deb-mag.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally: os.close(fd)

def safe_token(token):
    if not re.fullmatch(r'[0-9]{14}-[a-f0-9]{8}', token): raise MagError('Invalid backup ID')
    return token

def backup_files(paths, kind, runtime=None):
    token = time.strftime('%Y%m%d%H%M%S',time.gmtime()) + '-' + secrets.token_hex(4)
    directory = BACK / 'transactions' / token
    directory.mkdir(parents=True, mode=0o700)
    entries=[]
    for i,path in enumerate(dict.fromkeys(P(x) for x in paths)):
        row={'path':str(path),'file':str(i)}
        if path.is_symlink(): row.update(type='link', target=os.readlink(path))
        elif path.exists():
            s=path.stat()
            if not stat.S_ISREG(s.st_mode): raise MagError(f'Not a regular file: {path}')
            row.update(type='file', mode=stat.S_IMODE(s.st_mode), uid=s.st_uid, gid=s.st_gid)
            atomic(directory/str(i), path.read_bytes(), 0o600)
        else: row['type']='missing'
        entries.append(row)
    meta={'kind':kind,'entries':entries,'runtime':runtime or {},'state':'prepared'}
    atomic(directory/'manifest.json',json_text(meta),0o600)
    return token

def metadata(token): return read_json(BACK/'transactions'/safe_token(token)/'manifest.json')

def state_tx(token, status):
    path=BACK/'transactions'/safe_token(token)/'manifest.json'
    m=read_json(path); m['state']=status; atomic(path,json_text(m),0o600)

def restore_files(token, m):
    directory=BACK/'transactions'/safe_token(token)
    for row in reversed(m['entries']):
        path=P(row['path']); typ=row['type']
        if typ=='missing': path.unlink(missing_ok=True)
        elif typ=='file':
            atomic(path,(directory/row['file']).read_bytes(),row['mode']); os.chown(path,row['uid'],row['gid'])
        elif typ=='link':
            path.unlink(missing_ok=True); path.symlink_to(row['target'])
        else: raise MagError('Invalid backup entry')

def prune_backups():
    # Keep ten snapshots per category, including recovery snapshots.
    directory=BACK/'transactions'
    groups={}
    try:
        for item in directory.iterdir():
            if item.is_symlink() or not item.is_dir(): continue
            try:
                safe_token(item.name); meta=metadata(item.name)
                if meta['state'] in ('confirmed','rolled-back','not-applied','restored'):
                    groups.setdefault(meta['kind'],[]).append(item)
            except (MagError,OSError,ValueError,KeyError): continue
        for items in groups.values():
            for item in sorted(items,reverse=True)[10:]: shutil.rmtree(item)
    except OSError: pass

def capture_runtime(kind):
    if kind=='network':
        return {'ipv6':{k:run('sysctl','-n',f'net.ipv6.conf.{k}.disable_ipv6').stdout.strip() for k in ('default','all')}}
    if kind in ('firewall','ssh-firewall'):
        return {'v4':run('iptables-nft-save','-t','filter').stdout,
                'v6':run('ip6tables-nft-save','-t','filter').stdout}
    if kind=='forwarding': return {k:run('sysctl','-n',k).stdout.strip() for k in ('net.ipv4.ip_forward','net.ipv6.conf.all.forwarding','net.ipv6.conf.default.forwarding')}
    if kind=='time': return {'timezone':output('timedatectl','show','-p','Timezone','--value'),'ntp':output('timedatectl','show','-p','NTP','--value')}
    if kind=='hostname': return {'hostname':run('hostname').stdout.strip()}
    return {}

def activate_restored(m):
    kind=m['kind']; rt=m['runtime']
    if kind=='network':
        if 'ipv6' in rt:
            if rt['ipv6']['all']=='0': check_firewall_live(6,load_fw())
            for key in ('default','all'):
                run('sysctl','-w',f'net.ipv6.conf.{key}.disable_ipv6={rt["ipv6"][key]}')
        run('networkctl','reload'); run('systemctl','restart','systemd-resolved.service')
        verify_network_files(load_net())
    elif kind=='firewall':
        if not set(ssh_ports())<=set(load_fw()['tcp']): say('Restored firewall may restrict SSH.','Восстановленный firewall может ограничить SSH.','warning')
        for binary,key in [('iptables-nft-restore','v4'),('ip6tables-nft-restore','v6')]:
            if rt.get(key):
                apply_input(binary,rt[key])
                policy=re.search(r'^:FORWARD (DROP|ACCEPT) ',rt[key],re.M)
                if policy: run(binary.replace('-restore',''),'-w','5','-P','FORWARD',policy[1])
    elif kind=='ssh-firewall':
        # Restore the paired firewall and SSH snapshot, leaving Docker chains/NAT intact.
        profile=load_fw()
        run('sshd','-t')
        for version,binary,key in ((4,'iptables-nft-restore','v4'),(6,'ip6tables-nft-restore','v6')):
            if key not in rt: raise MagError('Incomplete SSH/firewall runtime backup')
            apply_input(binary,rt[key],True)
        for version,binary,key in ((4,'iptables-nft-restore','v4'),(6,'ip6tables-nft-restore','v6')):
            apply_input(binary,rt[key])
            run(binary.replace('-restore',''),'-w','5','-P','FORWARD',profile.get('forward_policy','DROP'))
            check_firewall_live(version,profile)
        if not set(ssh_ports())<=set(profile['tcp']): say('Restored SSH port may be restricted by firewall.','Восстановленный SSH-порт может быть ограничен firewall.','warning')
        run('systemctl','reload','ssh.service')
        for port in ssh_ports(): verify_ssh_listener(port)
    elif kind=='ssh':
        run('sshd','-t')
        if not set(ssh_ports())<=set(load_fw()['tcp']): say('Restored SSH port may be restricted by firewall.','Восстановленный SSH-порт может быть ограничен firewall.','warning')
        run('systemctl','reload','ssh.service')
    elif kind=='hostname': run('hostnamectl','set-hostname',rt['hostname'])
    elif kind=='docker':
        if DOCKER_CONF.exists() and not good('dockerd','--validate','--config-file',DOCKER_CONF): raise MagError('Restored Docker config validation failed')
        run('systemctl','restart','docker.service',timeout=120)
        run('docker','info',timeout=30)
    elif kind=='forwarding':
        for k,v in rt.items(): run('sysctl','-w',f'{k}={v}')
    elif kind=='time':
        if rt.get('timezone'): run('timedatectl','set-timezone',rt['timezone'])
        if rt.get('ntp') in ('yes','no'): run('timedatectl','set-ntp','true' if rt['ntp']=='yes' else 'false')
        if good('systemctl','is-active','--quiet','systemd-timesyncd.service'): run('systemctl','restart','systemd-timesyncd.service')
    elif kind=='journal': run('systemctl','restart','systemd-journald.service')
    elif kind=='apt': pass
    elif kind=='language': pass
    else: raise MagError(f'Unsupported restore category: {kind}')

def rollback_snapshot(token):
    m=metadata(token)
    restore_files(token,m)
    activate_restored(m)
    state_tx(token,'rolled-back'); log('ROLLBACK '+m['kind'])

def apply_change(kind, paths, action, runtime=None, precheck=None):
    real_system()
    with lock():
        if precheck: precheck()
        token=backup_files(paths,kind,runtime)
        try:
            action(); state_tx(token,'confirmed'); log('APPLIED '+kind)
        except BaseException as error:
            try: rollback_snapshot(token)
            except BaseException as recovery:
                state_tx(token,'recovery-needed')
                raise MagError(f'Apply failed: {error}; rollback failed: {recovery}. Use console and deb-mag-restore.') from recovery
            say('Previous configuration restored.','Предыдущая конфигурация восстановлена.','warning')
            raise
        prune_backups()
    say('[OK] Configuration saved.','[OK] Настройки сохранены.','success')

def restore_setting():
    real_system(); heading('CONFIGURATION RESTORE','ВОССТАНОВЛЕНИЕ НАСТРОЕК')
    allowed={'network','firewall','ssh','ssh-firewall','hostname','language','docker','forwarding','time','journal','apt'}
    records=[]
    directory=BACK/'transactions'
    with lock():
        if directory.exists():
            for item in sorted(directory.iterdir(),reverse=True):
                if item.is_symlink() or not item.is_dir(): continue
                try:
                    meta=metadata(item.name)
                    if meta['kind'] in allowed and meta['state'] in ('confirmed','rolled-back','restored','prepared','recovery-needed'):
                        records.append((item.name,meta))
                except (OSError,ValueError,KeyError,MagError): continue
        archives=manual_archives()
        for i,(token,meta) in enumerate(records,1):
            print(f'{i:2}. {token[:8]} {token[8:10]}:{token[10:12]}:{token[12:14]} UTC | {meta["kind"]} | {meta["state"]}')
        for i,path in enumerate(archives,len(records)+1): print(f'{i:2}. {path.name} | manual archive')
        print('file. External archive / Внешний архив')
        print('0. Exit / Выход')
        c=ask('Backup number','Номер копии','0')
        if c=='0': return
        if c=='file':
            path=P(ask('Trusted archive absolute path','Абсолютный путь доверенного архива'))
            if not path.is_absolute(): raise MagError('Absolute archive path required')
            return manual_restore(path)
        if not c.isdecimal() or not 1<=int(c)<=len(records)+len(archives): raise MagError('Invalid backup number')
        if int(c)>len(records): return manual_restore(archives[int(c)-len(records)-1])
        token,meta=records[int(c)-1]; kind=meta['kind']
        say('Network/SSH restore may disconnect you. Use the local console.','Восстановление сети/SSH может отключить соединение. Используйте консоль.','warning')
        if not yes('Restore selected configuration?','Восстановить выбранные настройки?'): return
        paths=[P(row['path']) for row in meta['entries']]
        if kind=='firewall': nft_backend()
        if kind=='ssh-firewall':
            nft_backend(); profile=load_fw()
            check_firewall_live(4,profile); check_firewall_live(6,profile)
        if kind=='network':
            # Old snapshots may predate profiles created by subsequent changes.
            paths=list(dict.fromkeys(paths+list(NETDIR.glob('10-deb-mag-*.network'))))
        before=backup_files(paths,kind,capture_runtime(kind))
        try:
            restore_files(token,meta)
            if kind=='network':
                wanted={profile_path(n) for n in load_net()['interfaces']}
                for path in NETDIR.glob('10-deb-mag-*.network'):
                    if path not in wanted: path.unlink()
            activate_restored(meta); state_tx(before,'restored'); log('RESTORE '+kind)
        except BaseException as error:
            try: rollback_snapshot(before)
            except BaseException as recovery:
                state_tx(before,'recovery-needed'); raise MagError(f'Restore failed: {error}; recovery failed: {recovery}') from recovery
            raise
        prune_backups()
    say('[OK] Configuration restored.','[OK] Настройки восстановлены.','success')

# -------- network --------
def iface_name(name):
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,15}',name) or name in ('lo','.','..'): raise MagError('Invalid interface name')
    return name

def address_pair(address,gateway,version,allow_onlink=False):
    try:
        if '/' not in address: raise ValueError('CIDR prefix is required')
        if '%' in address or '%' in gateway: raise ValueError('Do not add interface scope; interface is selected separately')
        a=ipaddress.ip_interface(address); g=ipaddress.ip_address(gateway)
        if a.version!=version or g.version!=version: raise ValueError('Wrong IP version')
        if a.ip.is_unspecified or a.ip.is_loopback or a.ip.is_multicast or a.ip.is_link_local: raise ValueError('Invalid server address')
        if g.is_unspecified or g.is_loopback or g.is_multicast or g==a.ip: raise ValueError('Invalid gateway')
        if version==4 and a.network.prefixlen<31 and a.ip in (a.network.network_address,a.network.broadcast_address): raise ValueError('Network/broadcast address')
        if version==4 and a.network.prefixlen<31 and g in (a.network.network_address,a.network.broadcast_address): raise ValueError('Network/broadcast gateway')
        off=g not in a.network and not (version==6 and g.is_link_local)
        if off and not allow_onlink: raise ValueError('Gateway outside subnet; explicit on-link approval required')
        return {'mode':'static','address':str(a),'gateway':str(g),'onlink':off}
    except ValueError as e: raise MagError(str(e)) from e

def parse_dns(values,ipv6_enabled=False):
    result=[]
    for value in values:
        if not isinstance(value,str) or '%' in value: raise MagError('Invalid DNS IP')
        try: a=ipaddress.ip_address(value)
        except ValueError as e: raise MagError('Invalid DNS IP') from e
        if a.is_unspecified or a.is_multicast or a.is_link_local or a.is_loopback or (a.version==6 and not ipv6_enabled): raise MagError('Unsupported DNS address')
        if str(a) not in result: result.append(str(a))
    if not 1<=len(result)<=4: raise MagError('Specify 1–4 DNS IP addresses')
    return result

def validate_net(s):
    if not isinstance(s,dict) or set(s)!={'ipv6_enabled','dns','interfaces'} or type(s['ipv6_enabled']) is not bool or not isinstance(s['interfaces'],dict): raise MagError('Invalid network state')
    # Preserve configured IPv6 resolvers while IPv6 is disabled; omit them from generated DNS config.
    parse_dns(s['dns'],True)
    if not any(ipaddress.ip_address(x).version==4 for x in s['dns']): raise MagError('At least one IPv4 DNS server is required')
    for name,p in s['interfaces'].items():
        iface_name(name)
        if not isinstance(p,dict) or set(p)-{'ipv4','ipv6'}: raise MagError('Invalid network profile')
        for k,ver,modes in [('ipv4',4,('dhcp','static')),('ipv6',6,('auto','static'))]:
            if k not in p: continue
            item=p[k]
            if item.get('mode') not in modes: raise MagError('Invalid address mode')
            if item['mode']=='static':
                if item != address_pair(item['address'],item['gateway'],ver,item.get('onlink') is True): raise MagError('Invalid static profile')
            elif set(item)!={'mode'}: raise MagError('Unexpected profile parameters')
    return s

def load_net():
    if not NET.exists(): raise MagError('Managed network state not installed; use Debian13-Base provisioner.')
    return validate_net(read_json(NET))

def render_network(s,name=None):
    validate_net(s)
    p=s['interfaces'].get(name,{}) if name else {}
    v4=p.get('ipv4',{'mode':'dhcp'}); v6=p.get('ipv6',{'mode':'auto'})
    enabled=s['ipv6_enabled']; auto6=enabled and v6['mode']=='auto'
    lines=['# Managed by deb-mag','[Match]',f'Name={iface_name(name)}' if name else 'Type=ether\nKind=!bridge veth vxlan macvlan ipvlan','', '[Network]',
           'DHCP='+('ipv4' if v4['mode']=='dhcp' else 'no'),
           'IPv6AcceptRA='+('yes' if auto6 else 'no'),
           'LinkLocalAddressing='+('ipv6' if enabled else 'no'), 'LLMNR=no','MulticastDNS=no']
    if v4['mode']=='static': lines.append('Address='+v4['address'])
    if enabled and v6['mode']=='static': lines.append('Address='+v6['address'])
    for item,dest in [(v4,'0.0.0.0/0'),(v6,'::/0')]:
        if item is v6 and not enabled: continue
        if item['mode']=='static':
            lines += ['', '[Route]',f'Destination={dest}', 'Gateway='+item['gateway']]
            if item['onlink']: lines.append('GatewayOnLink=yes')
    for section in ('DHCPv4','DHCPv6','IPv6AcceptRA'):
        lines += ['',f'[{section}]','UseDNS=no','UseDomains=no']
        if section in ('DHCPv4','DHCPv6'): lines.append('UseHostname=no')
    return '\n'.join(lines)+'\n'

def render_dns(s):
    dns=[x for x in s['dns'] if s['ipv6_enabled'] or ipaddress.ip_address(x).version==4]
    return '# Managed by deb-mag\n[Resolve]\nDNS=\nDNS='+' '.join(dns)+'\nFallbackDNS=\nDomains=~.\nLLMNR=no\nMulticastDNS=no\n'

def render_ipv6(s):
    value=0 if s['ipv6_enabled'] else 1
    return f'# Managed by deb-mag\nnet.ipv6.conf.default.disable_ipv6 = {value}\nnet.ipv6.conf.all.disable_ipv6 = {value}\nnet.ipv6.conf.all.forwarding = 0\n'

def profile_path(name): return NETDIR/f'10-deb-mag-{iface_name(name)}.network'

def links():
    try: raw=json.loads(output('ip','-d','-j','link','show') or '[]')
    except ValueError: return []
    return [x['ifname'] for x in raw if x.get('link_type')=='ether' and x.get('linkinfo',{}).get('info_kind') not in ('bridge','veth','vxlan','macvlan','ipvlan') and re.fullmatch(r'[A-Za-z0-9_.-]{1,15}',x.get('ifname',''))]

def managed_link(name):
    text=output('networkctl','--no-pager','status',name)
    m=re.search(r'Network File:\s+(\S+)',text)
    if not m or P(m.group(1)) not in (DEFAULT_NET,profile_path(name)): raise MagError(f'{name}: not managed by deb-mag; inspect networkctl status')

def choose_link():
    names=links()
    if not names: raise MagError('No Ethernet interface found')
    if len(names)==1: name=names[0]; field(tr('Interface','Интерфейс'),name)
    else:
        for i,name in enumerate(names,1): print(f'{i}. {name}')
        x=ask('Interface number','Номер интерфейса')
        if not x.isdigit() or not 1<=int(x)<=len(names): raise MagError('Invalid interface')
        name=names[int(x)-1]
    managed_link(name); return name

def network_ready():
    real_system()
    if not good('systemctl','is-active','--quiet','systemd-networkd.service') or not good('systemctl','is-active','--quiet','systemd-resolved.service'): raise MagError('systemd-networkd/resolved not active')
    for service in ('NetworkManager.service','networking.service'):
        if good('systemctl','is-active','--quiet',service): raise MagError(f'Conflicting network manager: {service}')
    if not DEFAULT_NET.exists() or not DNSFILE.exists() or not IPV6FILE.exists(): raise MagError('Managed base network files missing')
    if P('/etc/resolv.conf').resolve() not in (P('/run/systemd/resolve/stub-resolv.conf'),P('/run/systemd/resolve/resolv.conf')): raise MagError('/etc/resolv.conf is not managed by systemd-resolved')
    return load_net()

def verify_network_files(s):
    expected={DEFAULT_NET:render_network(s),DNSFILE:render_dns(s),IPV6FILE:render_ipv6(s)}
    expected.update({profile_path(n):render_network(s,n) for n in s['interfaces']})
    for path,text in expected.items():
        if not path.is_file() or path.read_text()!=text: raise MagError(f'External change or missing managed file: {path}')
    actual=set(NETDIR.glob('10-deb-mag-*.network'))
    if actual-set(expected): raise MagError('Untracked deb-mag network profile')

def check_network_addresses(old,new):
    wanted=[]
    for name in links():
        if output('cat',f'/sys/class/net/{name}/carrier')!='1': continue
        for version,key,default in ((4,'ipv4',{'mode':'dhcp'}),(6,'ipv6',{'mode':'auto'})):
            if version==6 and not new['ipv6_enabled']: continue
            before=old['interfaces'].get(name,{}).get(key,default)
            after=new['interfaces'].get(name,{}).get(key,default)
            if before==after and not (version==6 and not old['ipv6_enabled']): continue
            if version==6 and after['mode']=='auto': continue # RA may not be provided; not an apply failure.
            wanted.append((name,version,after))
    if not wanted: return
    deadline=time.monotonic()+35
    while True:
        missing=[]
        for name,version,profile in wanted:
            text=output('ip','-j',f'-{version}','addr','show','dev',name)
            rows=json.loads(text or '[]')
            addrs=[a for row in rows for a in row.get('addr_info',[]) if a.get('scope')=='global' and not a.get('tentative') and not a.get('dadfailed')]
            if profile['mode']=='static':
                target=ipaddress.ip_interface(profile['address'])
                address_ok=any(ipaddress.ip_address(a['local'])==target.ip and a['prefixlen']==target.network.prefixlen for a in addrs)
                routes=json.loads(output('ip','-j',f'-{version}','route','show','default','dev',name) or '[]')
                gateway_ok=any(r.get('gateway') and ipaddress.ip_address(r['gateway'])==ipaddress.ip_address(profile['gateway']) for r in routes)
                ok=address_ok and gateway_ok
            else:
                ifindex=rows[0].get('ifindex') if rows else None
                lease=P(f'/run/systemd/netif/leases/{ifindex}')
                lease_addr=''
                if ifindex is not None and lease.is_file():
                    match=re.search(r'^ADDRESS=(\S+)$',lease.read_text(),re.M)
                    if match: lease_addr=match.group(1)
                ok=any(a.get('dynamic') or 'dynamic' in a.get('flags',[]) or a.get('local')==lease_addr for a in addrs)
            if not ok: missing.append(f'{name}/IPv{version}')
        if not missing: return
        if time.monotonic()>=deadline: raise MagError('Address/gateway not applied: '+', '.join(missing))
        time.sleep(1)

def apply_network(old,new):
    validate_net(new); verify_network_files(old)
    for n in links(): managed_link(n)
    paths=[NET,DEFAULT_NET,DNSFILE,IPV6FILE]+[profile_path(n) for n in set(old['interfaces'])|set(new['interfaces'])]
    vals={k:output('sysctl','-n',f'net.ipv6.conf.{k}.disable_ipv6') for k in ('default','all')}
    if any(v not in ('0','1') for v in vals.values()): raise MagError('IPv6 sysctl unavailable')
    if old['ipv6_enabled']!=new['ipv6_enabled'] and new['ipv6_enabled']:
        check_firewall_live(6,load_fw())
    def action():
        atomic(NET,json_text(new),0o600)
        atomic(DEFAULT_NET,render_network(new)); atomic(DNSFILE,render_dns(new)); atomic(IPV6FILE,render_ipv6(new))
        for n in set(old['interfaces'])|set(new['interfaces']):
            if n in new['interfaces']: atomic(profile_path(n),render_network(new,n))
            else: profile_path(n).unlink(missing_ok=True)
        if old['ipv6_enabled']!=new['ipv6_enabled']:
            v=0 if new['ipv6_enabled'] else 1
            for k in ('default','all'): run('sysctl','-w',f'net.ipv6.conf.{k}.disable_ipv6={v}')
        run('networkctl','reload'); run('systemctl','restart','systemd-resolved.service')
        for n in links(): managed_link(n)
        verify_network_files(new)
        check_network_addresses(old,new)
        check_managed_routes(old,new)
        if output('sysctl','-n','net.ipv6.conf.all.disable_ipv6') != ('0' if new['ipv6_enabled'] else '1'): raise MagError('IPv6 state mismatch')
    def precheck():
        if load_net()!=old: raise MagError('Network state changed; reopen command')
        verify_network_files(old)
        for n in links(): managed_link(n)
        if new['ipv6_enabled'] and not old['ipv6_enabled']: check_firewall_live(6,load_fw())
    apply_change('network',paths,action,{'ipv6':vals},precheck)

def request_static(version):
    a=ask('IPv4/CIDR' if version==4 else 'IPv6/CIDR','IPv4/CIDR' if version==4 else 'IPv6/CIDR')
    g=ask('Gateway','Шлюз')
    try: return address_pair(a,g,version)
    except MagError as e:
        if 'outside subnet' not in str(e): raise
        say(str(e),color='warning')
        say('Using on-link gateway; verify the provider settings before applying.','Шлюз вне подсети; проверьте параметры хостера перед применением.','warning')
        return address_pair(a,g,version,True)

def ipv4_setting():
    s=network_ready(); name=choose_link(); new=copy.deepcopy(s)
    heading('IPv4 CONFIGURATION','НАСТРОЙКА IPv4')
    print(output('ip','-br','-4','addr','show','dev',name)); field('Mode',s['interfaces'].get(name,{}).get('ipv4',{'mode':'dhcp'})['mode'])
    say('1. Static IPv4\n2. DHCP\n3. DNS settings\n0. Exit','1. Статический IPv4\n2. DHCP\n3. Настройка DNS\n0. Выход')
    choice=ask('Select','Выбор','0')
    if choice=='0': return
    if choice=='3': return dns_setting()
    if choice not in ('1','2'): raise MagError('Invalid option')
    profile=request_static(4) if choice=='1' else {'mode':'dhcp'}
    if profile==s['interfaces'].get(name,{}).get('ipv4',{'mode':'dhcp'}):
        say('Already configured.','Уже настроено.','success'); return
    new['interfaces'].setdefault(name,{})['ipv4']=profile
    print(json_text(profile))
    say('Network change may disconnect SSH; keep console access.','Смена сети может отключить SSH; сохраните доступ к консоли.','warning')
    if yes('Apply IPv4 configuration?','Применить IPv4?'): apply_network(s,new)

def ipv6_setting():
    s=network_ready(); name=choose_link(); new=copy.deepcopy(s)
    heading('IPv6 CONFIGURATION','НАСТРОЙКА IPv6')
    say('1. Static IPv6\n2. Automatic (RA/SLAAC; DHCPv6 via RA)\n0. Exit','1. Статический IPv6\n2. Автоматически (RA/SLAAC; DHCPv6 через RA)\n0. Выход')
    choice=ask('Select','Выбор','0')
    if choice=='0': return
    if choice not in ('1','2'): raise MagError('Invalid option')
    profile=request_static(6) if choice=='1' else {'mode':'auto'}
    if s['ipv6_enabled'] and profile==s['interfaces'].get(name,{}).get('ipv6',{'mode':'auto'}):
        say('Already configured.','Уже настроено.','success'); return
    new['interfaces'].setdefault(name,{})['ipv6']=profile
    new['ipv6_enabled']=True; print(json_text(profile))
    say('Keep console access when changing network settings.','Сохраните доступ к консоли при изменении сети.','warning')
    if yes('Enable and apply IPv6?','Включить и применить IPv6?'): apply_network(s,new)

def ipv6_toggle(enabled):
    s=network_ready()
    if s['ipv6_enabled']==enabled: say('Already configured.','Уже настроено.'); return
    new=copy.deepcopy(s); new['ipv6_enabled']=enabled
    say('Keep console access when changing network settings.','Сохраните доступ к консоли при изменении сети.','warning')
    if yes('Apply IPv6 state change?', 'Изменить состояние IPv6?'): apply_network(s,new)

def dns_setting():
    s=network_ready(); new=copy.deepcopy(s)
    heading('DNS CONFIGURATION','НАСТРОЙКА DNS')
    field('DNS', ' '.join(s['dns']))
    text=ask('DNS IPs (space separated)','IP DNS через пробел',' '.join(s['dns']))
    new['dns']=parse_dns(text.split(),s['ipv6_enabled'])
    if not any(ipaddress.ip_address(x).version==4 for x in new['dns']): raise MagError('At least one IPv4 DNS required')
    if new==s: say('Already configured.','Уже настроено.','success'); return
    say('Keep console access when changing DNS.','Сохраните доступ к консоли при изменении DNS.','warning')
    if yes('Apply DNS configuration?','Применить DNS?'): apply_network(s,new)

# -------- firewall --------
def parse_ports(value):
    if not value.strip(): return []
    if not re.fullmatch(r'\s*\d+(?:[ ,]+\d+)*\s*',value): raise MagError('Use individual port numbers separated by spaces or commas')
    ports=sorted(set(int(x) for x in re.findall(r'\d+',value)))
    if any(not 1<=p<=65535 for p in ports) or len(ports)>128: raise MagError('Invalid port or too many ports')
    return ports

def validate_fw(s):
    if not isinstance(s,dict) or set(s)!={'tcp','udp'}: raise MagError('Invalid firewall state')
    for k in s:
        if not isinstance(s[k],list) or any(type(p) is not int for p in s[k]) or s[k]!=parse_ports(' '.join(map(str,s[k]))): raise MagError('Invalid firewall port list')
    return s

def load_fw():
    if not FW.exists(): raise MagError('Managed firewall not provisioned')
    return validate_fw(read_json(FW))

def render_fw(s,version):
    validate_fw(s)
    lines=['*filter',':INPUT DROP [0:0]',':FORWARD DROP [0:0]',':OUTPUT ACCEPT [0:0]',
           '-A INPUT -i lo -j ACCEPT','-A INPUT -m conntrack --ctstate INVALID -j DROP',
           '-A INPUT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT',
           '-A INPUT -p '+('icmp' if version==4 else 'ipv6-icmp')+' -j ACCEPT',
           '-A INPUT -p udp -m udp --sport '+('67 --dport 68' if version==4 else '547 --dport 546')+' -j ACCEPT']
    for proto in ('tcp','udp'):
        for port in s[proto]: lines.append(f'-A INPUT -p {proto} -m {proto} --dport {port} -j ACCEPT')
    return '\n'.join(lines+['COMMIT',''])

def normalized_rules(text):
    result=[]
    for raw in text.splitlines():
        line=raw.strip()
        if not line or line.startswith('#'): continue
        line=re.sub(r'\[\d+:\d+\]','[0:0]',line)
        line=re.sub(r'--ctstate ([A-Z,]+)',lambda m:'--ctstate '+','.join(sorted(m.group(1).split(','))),line)
        line=line.replace('-p icmpv6','-p ipv6-icmp')
        if line.startswith('-A INPUT '):
            args=shlex.split(line); opts={}
            for key in ('-s','-i'):
                if key in args:
                    i=args.index(key); opts[key]=args[i+1]; del args[i:i+2]
            if '-s' in opts: opts['-s']=str(ipaddress.ip_network(opts['-s'],strict=False))
            line=' '.join(args[:2]+[x for k in ('-s','-i') if k in opts for x in (k,opts[k])]+args[2:])
        result.append(line)
    return result

def nft_backend():
    for command in ('iptables','ip6tables'):
        if '(nf_tables)' not in output(command,'--version'): raise MagError(f'{command}: nft backend required')

def input_rules(text):
    return [line for line in normalized_rules(text) if line.startswith((':INPUT ', '-A INPUT '))]

def apply_input(binary,text,check_only=False):
    lines=input_rules(text)
    if not lines or not re.fullmatch(r':INPUT (DROP|ACCEPT) \[0:0\]',lines[0]): raise MagError('Invalid INPUT policy in backup')
    data='\n'.join(['*filter',lines[0],'-F INPUT',*lines[1:],'COMMIT',''])
    args=[binary,'-w','5','--noflush']
    if check_only: args.append('--test')
    run(*args,data=data)

def check_firewall_live(version,s):
    nft_backend(); binary='iptables-nft-save' if version==4 else 'ip6tables-nft-save'
    actual=run(binary,'-t','filter').stdout
    expected=render_fw(s,version)
    # Docker manages FORWARD and its own chains. We only own INPUT at runtime.
    if input_rules(actual)!=input_rules(expected): raise MagError(f'IPv{version}: unmanaged or modified live INPUT rules')
    if not {':FORWARD '+s.get('forward_policy','DROP')+' [0:0]',':OUTPUT ACCEPT [0:0]'} <= set(normalized_rules(actual)):
        raise MagError(f'IPv{version}: unexpected base policy')
    path=V4FILE if version==4 else V6FILE
    if not path.is_file() or normalized_rules(path.read_text())!=normalized_rules(expected): raise MagError(f'IPv{version}: persistent firewall differs from managed profile')
    return actual

def ssh_ports():
    text=run('sshd','-T').stdout
    return sorted(set(int(x) for x in re.findall(r'^port (\d+)$',text,re.M)))

def firewall_setting():
    real_system(); s=load_fw()
    a=check_firewall_live(4,s); b=check_firewall_live(6,s)
    heading('FIREWALL (iptables-nft)','МЕЖСЕТЕВОЙ ЭКРАН (iptables-nft)')
    field('INPUT/FORWARD/OUTPUT','DROP / DROP / ACCEPT')
    field('TCP',','.join(map(str,s['tcp']))); field('UDP',','.join(map(str,s['udp'])) or '-')
    say('1. Set allowed ports\n2. Show rules\n0. Exit','1. Разрешённые порты\n2. Показать правила\n0. Выход')
    c=ask('Select','Выбор','0')
    if c=='0': return
    if c=='2': print(a); print(b); return
    if c!='1': raise MagError('Invalid option')
    say('Enter the complete port list; type NONE for an empty list.','Введите полный список портов; NONE для пустого списка.')
    t=ask('TCP','TCP',','.join(map(str,s['tcp'])) or 'NONE'); u=ask('UDP','UDP',','.join(map(str,s['udp'])) or 'NONE')
    new={'tcp':parse_ports('' if t.upper()=='NONE' else t),'udp':parse_ports('' if u.upper()=='NONE' else u)}
    if not set(ssh_ports())<=set(new['tcp']): raise MagError('Keep all current SSH ports allowed')
    if new==s: say('Already configured.','Уже настроено.','success'); return
    print(json_text(new))
    if not yes('Apply firewall?','Применить firewall?'): return
    r4=render_fw(new,4); r6=render_fw(new,6)
    def action():
        for binary,text in [('iptables-nft-restore',r4),('ip6tables-nft-restore',r6)]: apply_input(binary,text,True)
        atomic(FW,json_text(new),0o600); atomic(V4FILE,r4,0o600); atomic(V6FILE,r6,0o600)
        apply_input('iptables-nft-restore',r4); apply_input('ip6tables-nft-restore',r6)
        check_firewall_live(4,new); check_firewall_live(6,new)
    def precheck():
        if load_fw()!=s or not set(ssh_ports())<=set(new['tcp']): raise MagError('Firewall/SSH state changed; reopen command')
        check_firewall_live(4,s); check_firewall_live(6,s)
    apply_change('firewall',[FW,V4FILE,V6FILE],action,{'v4':a,'v6':b},precheck)

# -------- SSH --------
def render_ssh(port,secure):
    if type(port) is not int or not 1<=port<=65535: raise MagError('Invalid SSH port')
    return f'''# Managed by deb-mag
Port {port}
PermitRootLogin {'no' if secure else 'yes'}
PasswordAuthentication {'no' if secure else 'yes'}
PubkeyAuthentication {'yes' if secure else 'no'}
AuthenticationMethods {'publickey' if secure else 'password'}
KbdInteractiveAuthentication no
PermitEmptyPasswords no
MaxAuthTries 3
LoginGraceTime 30
ClientAliveInterval 60
ClientAliveCountMax 3
X11Forwarding no
UseDNS no
AllowTcpForwarding yes
'''

def ssh_effective(user):
    raw=run('sshd','-T','-C',f'user={user},host=localhost,addr=127.0.0.1').stdout
    values=dict(line.split(' ',1) for line in raw.splitlines() if ' ' in line)
    if values.get('permitrootlogin')=='without-password': values['permitrootlogin']='prohibit-password'
    return values

def ssh_setting():
    real_system()
    if not SSHFILE.is_file() or not SSHFILE.read_text().startswith('# Managed by deb-mag\n'): raise MagError('Managed SSH configuration not provisioned')
    if good('systemctl','is-active','--quiet','ssh.socket') or not good('systemctl','is-active','--quiet','ssh.service'): raise MagError('Expected active ssh.service, without socket activation')
    ports=ssh_ports(); s=load_fw(); check_firewall_live(4,s); check_firewall_live(6,s)
    heading('SSH CONFIGURATION','НАСТРОЙКА SSH'); field('Port',','.join(map(str,ports)))
    current=ssh_effective('root'); field('Root login',current.get('permitrootlogin')); field('Password auth',current.get('passwordauthentication'))
    say('1. Initial mode: root/password\n2. Secure mode: non-root/key only\n0. Exit','1. Начальный режим: root/пароль\n2. Защищённый режим: пользователь/ключ\n0. Выход')
    c=ask('Select','Выбор','0')
    if c=='0': return
    if c not in ('1','2'): raise MagError('Invalid option')
    port=ask('SSH port','Порт SSH',str(ports[0]))
    if not port.isdecimal() or not 1<=int(port)<=65535: raise MagError('Invalid port')
    port=int(port)
    if port not in s['tcp']: raise MagError('First allow the new TCP port in firewall-setting')
    secure=c=='2'; user='root'
    if secure:
        user=ask('Existing sudo user','Существующий sudo-пользователь')
        if not re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}',user) or user=='root': raise MagError('Invalid non-root user')
        try: account=pwd.getpwnam(user); sudo_gid=grp.getgrnam('sudo').gr_gid
        except KeyError as e: raise MagError('User or sudo group missing') from e
        if account.pw_uid==0 or sudo_gid not in os.getgrouplist(user,account.pw_gid): raise MagError('User must be in sudo group')
        key=P(account.pw_dir)/'.ssh/authorized_keys'
        if not key.is_file() or key.stat().st_uid not in (0,account.pw_uid) or key.stat().st_mode & 0o022 or not good('ssh-keygen','-l','-f',key): raise MagError('Valid authorized_keys required')
        say('Keep the local console available; test a new SSH session after applying.','Оставьте доступ к консоли; после применения проверьте новое SSH-подключение.','warning')
    else:
        # Do not enable root/password remotely by accident; explicit confirmation follows.
        say('Root password login increases exposure. A valid root password is required.','Вход root по паролю повышает риск. Нужен действующий пароль root.','warning')
        status=output('passwd','-S','root').split()
        if len(status)<2 or status[1]!='P': raise MagError('Set a root password locally first')
    say('Changing SSH may disconnect you. Keep console access.','Изменение SSH может прервать связь. Сохраните доступ к консоли.','warning')
    if not yes('Apply SSH configuration?','Применить настройки SSH?'): return
    def action():
        atomic(SSHFILE,render_ssh(port,secure),0o600); run('sshd','-t')
        expected={'permitrootlogin':'no' if secure else 'yes','passwordauthentication':'no' if secure else 'yes','pubkeyauthentication':'yes' if secure else 'no','kbdinteractiveauthentication':'no','authenticationmethods':'publickey' if secure else 'password'}
        for who in set(['root',user]):
            effective=ssh_effective(who)
            if any(effective.get(k)!=v for k,v in expected.items()): raise MagError('Effective sshd settings conflict with managed configuration')
        if ssh_ports()!=[port]: raise MagError('Conflicting Port directives')
        run('systemctl','reload','ssh.service')
        time.sleep(1)
        if not output('ss','-H','-ltn','sport','=',f':{port}'): raise MagError('New SSH port is not listening')
    def precheck():
        if load_fw()!=s or ssh_ports()!=ports: raise MagError('Firewall/SSH state changed; reopen command')
        check_firewall_live(4,s); check_firewall_live(6,s)
    apply_change('ssh',[SSHFILE],action,precheck=precheck)

# -------- system commands --------
def hostname_setting():
    real_system(); old=output('hostnamectl','--static') or output('hostname')
    heading('HOSTNAME','ИМЯ СЕРВЕРА'); field('Current',old)
    name=ask('New hostname','Новое имя',old)
    if not re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?',name): raise MagError('Use a single hostname label (1–63 characters)')
    if name==old: return
    if not yes('Apply hostname?','Применить имя?'): return
    def action():
        run('hostnamectl','set-hostname',name)
        path=P('/etc/hosts'); lines=path.read_text().splitlines(); found=False
        for i,line in enumerate(lines):
            if re.match(r'^\s*127\.0\.1\.1\s+',line):
                # Preserve other local aliases and comments.
                data,sep,comment=line.partition('#'); parts=data.split(); aliases=parts[2:]
                lines[i]='127.0.1.1\t'+name+(' '+' '.join(aliases) if aliases else '')+(' #'+comment if sep else ''); found=True
        if not found: lines.append('127.0.1.1\t'+name)
        atomic(path,'\n'.join(lines)+'\n')
        if output('hostnamectl','--static')!=name: raise MagError('Hostname verification failed')
    apply_change('hostname',[P('/etc/hostname'),P('/etc/hosts')],action,{'hostname':old})

def language_setting():
    real_system(); heading('LANGUAGE','ЯЗЫК'); say('1. English\n2. Русский\n0. Exit')
    c=ask('Select','Выбор','0')
    if c=='0': return
    if c not in ('1','2'): raise MagError('Invalid option')
    code='en' if c=='1' else 'ru'; locale='en_US.UTF-8' if code=='en' else 'ru_RU.UTF-8'
    if locale.lower().replace('-','') not in output('locale','-a').lower().replace('-','').splitlines(): raise MagError('Locale missing; generate it with locale-gen')
    if not yes('Change system locale and menu?','Изменить язык системы и меню?'): return
    with lock():
        token=backup_files([P('/etc/locale.conf'),MENU],'language')
        try:
            menu=read_json(MENU); menu['language']=code
            run('update-locale','--reset',f'LANG={locale}')
            atomic(MENU,json_text(menu),0o600); state_tx(token,'confirmed'); log('LANGUAGE UPDATED'); prune_backups()
        except BaseException:
            restore_files(token,metadata(token)); state_tx(token,'rolled-back'); raise
    say('New login sessions use the new locale.','Новые сеансы входа используют новый язык.','success')

def swap_info():
    return output('swapon','--show=NAME,TYPE,SIZE,USED,PRIO','--bytes') or 'No active swap'

def swap_setting():
    real_system(); heading('SWAP MANAGEMENT','УПРАВЛЕНИЕ SWAP'); print(swap_info())
    say('1. Add managed swapfile\n2. Remove managed swapfile (unused only)\n0. Exit','1. Добавить swap-файл\n2. Удалить swap-файл (только неиспользуемый)\n0. Выход')
    c=ask('Select','Выбор','0')
    if c=='0': return
    if c not in ('1','2'): raise MagError('Invalid option')
    with lock():
        text=FSTAB.read_text(); exists=SWAPFILE.exists() or SWAPFILE.is_symlink()
        lines=text.splitlines(); managed=SWAPLINE in lines
        if c=='1':
            if exists or any(line.split('#')[0].split()[:1]==[str(SWAPFILE)] for line in lines): raise MagError('Swapfile already exists; remove it first if safe')
            if output('findmnt','-n','-o','FSTYPE','--target','/')!='ext4': raise MagError('Managed swapfile supported on ext4 only')
            val=ask('Additional swap GiB (integer)','Дополнительный swap, ГиБ (целое)','1')
            if not val.isdecimal() or not 1<=int(val)<=64: raise MagError('Size must be 1–64 GiB')
            size=int(val)*1024**3
            if shutil.disk_usage('/').free<size+512*1024**2: raise MagError('Insufficient free disk space (512 MiB reserve required)')
            if not yes('Create and activate swapfile?','Создать и включить swap-файл?'): return
            token=backup_files([FSTAB],'swap'); active=False
            try:
                fd=os.open(SWAPFILE,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                with os.fdopen(fd,'wb') as f:
                    block=b'\0'*(4*1024**2)
                    for _ in range(size//len(block)): f.write(block)
                    f.flush(); os.fsync(f.fileno())
                run('mkswap',SWAPFILE,timeout=60); run('swapon',SWAPFILE); active=True
                atomic(FSTAB,text.rstrip('\n')+'\n'+SWAPLINE+'\n'); run('systemctl','daemon-reload'); state_tx(token,'confirmed'); log('SWAP ADDED'); prune_backups()
            except BaseException:
                if active: run('swapoff',SWAPFILE)
                restore_files(token,metadata(token)); SWAPFILE.unlink(missing_ok=True); state_tx(token,'rolled-back'); raise
        else:
            if not exists or not managed or SWAPFILE.is_symlink() or not SWAPFILE.is_file(): raise MagError('No managed swapfile found')
            active=False
            for line in run('swapon','--show=NAME,USED','--bytes','--noheadings','--raw').stdout.splitlines():
                parts=line.split()
                if parts and parts[0]==str(SWAPFILE):
                    if len(parts)!=2 or parts[1]!='0': raise MagError('Swapfile in use; removal refused to avoid memory exhaustion')
                    active=True
            if not yes('Remove unused managed swapfile?','Удалить неиспользуемый swap-файл?'): return
            token=backup_files([FSTAB],'swap')
            try:
                if active: run('swapoff',SWAPFILE)
                atomic(FSTAB,'\n'.join(x for x in lines if x!=SWAPLINE)+'\n'); run('systemctl','daemon-reload')
                state_tx(token,'confirmed'); SWAPFILE.unlink(); log('SWAP REMOVED'); prune_backups()
            except BaseException:
                restore_files(token,metadata(token))
                if active and SWAPFILE.exists(): run('swapon',SWAPFILE,check=False)
                state_tx(token,'rolled-back'); raise
    print(swap_info())

# -------- credentials and Docker --------
DOCKER_CONF=P('/etc/docker/daemon.json')
DOCKER_KEY=P('/etc/apt/keyrings/deb-mag-docker.asc')
DOCKER_SOURCE=P('/etc/apt/sources.list.d/deb-mag-docker.sources')
DOCKER_PACKAGES=('docker-ce','docker-ce-cli','containerd.io','docker-buildx-plugin','docker-compose-plugin')

def installed_package(name):
    return output('dpkg-query','-W','-f=${db:Status-Status}',name)=='installed'

def password_setting():
    real_system(); heading('PASSWORD SETTINGS','СМЕНА ПАРОЛЯ')
    user=ask('Existing user','Существующий пользователь','root')
    try: account=pwd.getpwnam(user)
    except KeyError as e: raise MagError('User does not exist') from e
    if account.pw_name.startswith('-') or account.pw_shell.endswith(('/nologin','/false')): raise MagError('Not a login account')
    # passwd owns the interactive, non-echoed conversation; never capture credentials.
    with lock():
        if subprocess.run(['/usr/bin/passwd','--',account.pw_name]).returncode: raise MagError('Password was not changed')
        log('PASSWORD UPDATED')
    say('[OK] Password changed.','[OK] Пароль изменён.','success')

def apt_action(*args):
    env={**os.environ,'LC_ALL':'C','DEBIAN_FRONTEND':'noninteractive','NEEDRESTART_MODE':'l'}
    result=subprocess.run(['/usr/bin/apt-get','-o','Acquire::Retries=3','-o','APT::Update::Error-Mode=any','-o','APT::Get::AutomaticRemove=false','-o','Dpkg::Options::=--force-confdef','-o','Dpkg::Options::=--force-confold',*args],env=env,timeout=1800)
    if result.returncode: raise MagError('APT failed; inspect output; package changes are not atomic')

def docker_status():
    heading('DOCKER STATUS','СОСТОЯНИЕ DOCKER')
    for name in DOCKER_PACKAGES: field(name,output('dpkg-query','-W','-f=${Version}',name) if installed_package(name) else 'NOT INSTALLED')
    field('Service',output('systemctl','is-active','docker.service') or 'INACTIVE / NOT INSTALLED')
    if good('systemctl','is-active','--quiet','docker.service'):
        print(output('docker','info','--format','Root={{.DockerRootDir}} | Containers={{.Containers}} | Running={{.ContainersRunning}} | Images={{.Images}} | Logging={{.LoggingDriver}}',timeout=20))
        print(output('docker','compose','version')); print(output('docker','buildx','version'))
    say('Published ports may bypass host INPUT. Use loopback bindings or DOCKER-USER rules.','Опубликованные порты могут обходить INPUT. Используйте loopback или правила DOCKER-USER.','warning')

def docker_install():
    real_system(); heading('DOCKER CE INSTALL','УСТАНОВКА DOCKER CE')
    if all(installed_package(p) for p in DOCKER_PACKAGES): say('Already installed.','Уже установлен.'); return
    conflicts=[p for p in ('docker.io','docker-compose','docker-doc','podman-docker','containerd','runc') if installed_package(p)]
    if conflicts: raise MagError('Conflicting packages; remove manually after review: '+', '.join(conflicts))
    if output('dpkg','--print-architecture')!='amd64': raise MagError('Expected amd64')
    for path in [P('/etc/apt/sources.list'),*P('/etc/apt/sources.list.d').glob('*.list'),*P('/etc/apt/sources.list.d').glob('*.sources')]:
        if path!=DOCKER_SOURCE and path.is_file() and 'download.docker.com/linux/debian' in path.read_text(): raise MagError(f'Existing Docker repository in {path}; review manually')
    if not yes('Install official Docker CE, Compose and Buildx (Internet required)?','Установить Docker CE, Compose и Buildx (нужен интернет)?'): return
    with lock():
        refreshed=False
        if DOCKER_SOURCE.exists() or DOCKER_KEY.exists():
            if not (DOCKER_SOURCE.is_file() and DOCKER_KEY.is_file()): raise MagError('Incomplete existing Docker source; review manually')
            if DOCKER_SOURCE.read_text()!=docker_source_text(): raise MagError('Existing Docker source differs; review manually')
        else:
            with tempfile.TemporaryDirectory() as td:
                key=P(td)/'docker.asc'
                run('curl','--proto','=https','--tlsv1.2','-fsSL','--retry','3','--max-time','60','https://download.docker.com/linux/debian/gpg','-o',key,timeout=90)
                data=key.read_bytes()
                if not data.startswith(b'-----BEGIN PGP PUBLIC KEY BLOCK-----'): raise MagError('Invalid Docker repository key')
                token=backup_files([DOCKER_KEY,DOCKER_SOURCE],'docker-repo')
                try:
                    atomic(DOCKER_KEY,data); atomic(DOCKER_SOURCE,docker_source_text()); apt_action('update'); refreshed=True
                    state_tx(token,'confirmed')
                except BaseException:
                    restore_files(token,metadata(token)); state_tx(token,'rolled-back'); raise
        if not refreshed: apt_action('update')
        apt_action('-y','--no-install-recommends','--no-remove','install',*DOCKER_PACKAGES)
        run('systemctl','enable','--now','docker.service',timeout=120)
        run('docker','info',timeout=30); run('docker','compose','version'); run('docker','buildx','version')
        log('DOCKER INSTALLED'); prune_backups()
    docker_status()

def docker_source_text():
    return 'Types: deb\nURIs: https://download.docker.com/linux/debian\nSuites: trixie\nComponents: stable\nArchitectures: amd64\nSigned-By: '+str(DOCKER_KEY)+'\n'

def docker_setting():
    real_system(); heading('DOCKER SETTINGS','НАСТРОЙКА DOCKER')
    if not installed_package('docker-ce'): raise MagError('Install Docker CE first')
    if DOCKER_CONF.is_symlink(): raise MagError('Review symlinked daemon.json manually')
    config=read_json(DOCKER_CONF) if DOCKER_CONF.exists() else {}
    if not isinstance(config,dict): raise MagError('Invalid daemon.json')
    new=copy.deepcopy(config)
    say('1. Configure log rotation (json-file)\n2. Show logging configuration\n0. Exit','1. Настроить ротацию логов (json-file)\n2. Показать настройки логов\n0. Выход')
    c=ask('Select','Выбор','0')
    if c=='0': return
    if c=='2':
        # daemon.json may contain credentials for proxies; avoid printing it.
        field('Config path',DOCKER_CONF); field('Log driver',config.get('log-driver','default')); field('Max size',config.get('log-opts',{}).get('max-size','default')); field('Max files',config.get('log-opts',{}).get('max-file','default')); return
    if c!='1': raise MagError('Invalid option')
    opts=config.get('log-opts',{})
    size=ask('Max log size (MiB)','Максимальный лог (МиБ)','10')
    count=ask('Max log files','Количество файлов','3')
    if not size.isdecimal() or not 1<=int(size)<=1024 or not count.isdecimal() or not 1<=int(count)<=20: raise MagError('Invalid log rotation limits')
    new['log-driver']='json-file'; new['log-opts']={**(opts if config.get('log-driver','json-file')=='json-file' else {}),'max-size':size+'m','max-file':count}
    if new==config: say('Already configured.','Уже настроено.'); return
    say('Docker will restart. Existing containers keep their original logging settings.','Docker перезапустится. Существующие контейнеры сохранят прежние настройки логов.','warning')
    if not yes('Apply Docker configuration?','Применить настройки Docker?'): return
    def action():
        with tempfile.TemporaryDirectory() as td:
            path=P(td)/'daemon.json'; atomic(path,json_text(new),0o600)
            if not good('dockerd','--validate','--config-file',path): raise MagError('Docker daemon configuration validation failed')
        atomic(DOCKER_CONF,json_text(new),0o600)
        run('systemctl','restart','docker.service',timeout=120); run('docker','info',timeout=30)
    def precheck():
        if (read_json(DOCKER_CONF) if DOCKER_CONF.exists() else {})!=config: raise MagError('Docker configuration changed; reopen command')
    apply_change('docker',[DOCKER_CONF],action,precheck=precheck)

def docker_update():
    real_system(); heading('DOCKER UPDATE','ОБНОВЛЕНИЕ DOCKER')
    packages=[p for p in (*DOCKER_PACKAGES,'docker-ce-rootless-extras') if installed_package(p)]
    if not installed_package('docker-ce'): raise MagError('Docker CE is not installed')
    if not yes('Update installed Docker packages? Containers may restart.','Обновить пакеты Docker? Контейнеры могут перезапуститься.'): return
    with lock():
        apt_action('update'); apt_action('-y','--only-upgrade','--no-remove','install',*packages)
        run('docker','info',timeout=30); log('DOCKER UPDATED')
    docker_status()

def removal_plan(packages):
    plan=run('apt-get','-s','remove',*packages,timeout=120).stdout
    extra={line.split()[1] for line in plan.splitlines() if line.startswith('Remv ')}-set(packages)
    if extra: raise MagError('APT would also remove: '+', '.join(sorted(extra)))

def check_default_docker_data():
    if not good('systemctl','is-active','--quiet','docker.service'): raise MagError('Run the local Docker service to verify the data root before cleanup')
    if output('docker','info','--format','{{.DockerRootDir}}')!='/var/lib/docker': raise MagError('Custom Docker data-root; manual cleanup required')
    config=read_json(DOCKER_CONF) if DOCKER_CONF.exists() else {}
    if any(key in config for key in ('containerd','containerd-namespace','containerd-plugins-namespace')): raise MagError('Custom containerd configuration; manual cleanup required')
    import tomllib
    pid=output('systemctl','show','-p','MainPID','--value','containerd.service')
    if not pid.isdecimal() or int(pid)<=1: raise MagError('Cannot identify containerd service')
    cmdline=P(f'/proc/{pid}/cmdline').read_bytes().rstrip(b'\0').split(b'\0')
    if len(cmdline)!=1: raise MagError('Custom containerd command line; manual cleanup required')
    config=tomllib.loads(run('containerd','config','dump').stdout)
    version = config.get('version')
    if version == 4:
        grpc = config.get('plugins', {}).get('io.containerd.server.v1.grpc', {})
    elif version in (1, 2, 3):
        grpc = config.get('grpc', {})
    else:
        raise MagError(f'Unsupported containerd config version: {version}')
    address = grpc.get('address')
    if (config.get('root') != '/var/lib/containerd' or not isinstance(address, str)
            or not address.startswith('/') or P(address).resolve() != P('/run/containerd/containerd.sock')):
        raise MagError('Custom containerd storage/socket; manual cleanup required')
    namespaces=set(run('ctr','--address','/run/containerd/containerd.sock','namespaces','list','-q').stdout.split())
    if namespaces-{'moby','plugins.moby'}: raise MagError('Non-Docker containerd namespaces found; manual cleanup required')
    # Do not recurse into independent datasets, volumes or mounted filesystems.
    for path in (P('/var/lib/docker'),P('/var/lib/containerd')):
        if path.is_symlink() or path.resolve()!=path: raise MagError(f'Custom or symlinked data path: {path}')

def ensure_unmounted_data():
    mounts=json.loads(run('findmnt','-J','-o','TARGET').stdout)
    def targets(rows):
        for row in rows:
            yield P(row['target'])
            yield from targets(row.get('children',[]))
    for target in targets(mounts['filesystems']):
        for path in (P('/var/lib/docker'),P('/var/lib/containerd')):
            if target.is_relative_to(path): raise MagError(f'Mount remains at {target}; data preserved')

def docker_uninstall():
    real_system(); heading('DOCKER UNINSTALL','УДАЛЕНИЕ DOCKER')
    packages=[p for p in (*DOCKER_PACKAGES,'docker-ce-rootless-extras') if installed_package(p)]
    if not packages: say('Docker CE packages not installed.','Пакеты Docker CE не установлены.'); return
    say('1. Remove packages, KEEP ALL DATA (default)\n2. Remove packages AND standard Docker/containerd data\n0. Exit','1. Удалить пакеты, СОХРАНИТЬ ВСЕ ДАННЫЕ (по умолчанию)\n2. Удалить пакеты И стандартные данные Docker/containerd\n0. Выход')
    c=ask('Select','Выбор','1')
    if c=='0': return
    if c not in ('1','2'): raise MagError('Invalid option')
    wipe=c=='2'
    removal_plan(packages)
    if wipe:
        check_default_docker_data()
        say('IRREVERSIBLE: delete /var/lib/docker and /var/lib/containerd, including images, containers and volumes. External bind mounts are not deleted.','НЕОБРАТИМО: удалить /var/lib/docker и /var/lib/containerd, включая образы, контейнеры и тома. Внешние bind mounts не удаляются.','error')
    if not yes('Remove packages and DELETE data?' if wipe else 'Remove Docker CE packages, keeping data?','Удалить пакеты И ДАННЫЕ?' if wipe else 'Удалить пакеты Docker CE, сохранив данные?'): return
    with lock():
        removal_plan(packages)
        if wipe: check_default_docker_data()
        apt_action('-y','remove',*packages)
        if any(installed_package(p) for p in packages): raise MagError('Some packages remain; data preserved')
        if wipe:
            if good('systemctl','is-active','--quiet','docker.service') or good('systemctl','is-active','--quiet','containerd.service'): raise MagError('Services still active; data preserved')
            ensure_unmounted_data()
            for path in (P('/var/lib/docker'),P('/var/lib/containerd')):
                if path.is_symlink() or path.resolve()!=path: raise MagError(f'Unsafe data path: {path}')
            for path in (P('/var/lib/docker'),P('/var/lib/containerd')):
                if path.exists(): shutil.rmtree(path)
        log('DOCKER PACKAGES REMOVED' + (' AND DATA' if wipe else ''))
    say('[OK] Docker packages removed.'+(' Standard data deleted.' if wipe else ' Data retained.'),'[OK] Пакеты Docker удалены.'+(' Стандартные данные удалены.' if wipe else ' Данные сохранены.'),'success')

    say('Docker firewall rules may remain until reboot; reboot when convenient.','Правила Docker могут остаться до перезагрузки; перезагрузите сервер в удобное время.','warning')

# -------- read-only diagnostics --------
def ipv4_status():
    heading('IPv4 STATUS','СОСТОЯНИЕ IPv4')
    print(output('ip','-br','-4','addr') or 'No data')
    print(output('ip','-4','route') or 'No IPv4 route')
    print(output('resolvectl','dns') or 'Resolver status unavailable')

def ipv6_status():
    heading('IPv6 STATUS','СОСТОЯНИЕ IPv6')
    enabled=output('sysctl','-n','net.ipv6.conf.all.disable_ipv6')
    field('Kernel state', {'0':'ENABLED','1':'DISABLED'}.get(enabled,'UNKNOWN'))
    print(output('ip','-br','-6','addr') or 'No IPv6 addresses')
    print(output('ip','-6','route','show','default') or 'No IPv6 default route')
    if enabled=='0':
        field('HTTPS IPv6', 'OK' if good('curl','-6','-fsS','--connect-timeout','3','--max-time','6','-o','/dev/null','https://deb.debian.org/',timeout=8) else 'NOT REACHABLE / DNS FAILURE')

def status():
    heading('SYSTEM STATUS','СОСТОЯНИЕ СИСТЕМЫ')
    field(tr('Hostname','Имя'),output('hostname')); field('OS',output('grep','^PRETTY_NAME=','/etc/os-release').replace('PRETTY_NAME=','').strip('"'))
    field(tr('Kernel','Ядро'),output('uname','-r')); field('CPU',output('nproc')); field('Uptime',output('uptime','-p'))
    field('Load', ' / '.join(P('/proc/loadavg').read_text().split()[:3]) if P('/proc/loadavg').exists() else 'N/A')
    print(output('free','-h') or 'Memory unavailable'); print(output('df','-hT','/') or 'Disk unavailable')
    print(output('ip','-br','addr') or 'Network unavailable'); field('IPv4 default route',output('ip','-4','route','show','default'))
    field('IPv6 disabled',output('sysctl','-n','net.ipv6.conf.all.disable_ipv6')); print(output('resolvectl','dns') or 'Resolver status unavailable')
    field('SSH',output('systemctl','is-active','ssh.service') or 'UNKNOWN'); field('SSH port',','.join(re.findall(r'^port (\d+)$',output('sshd','-T'),re.M)))
    field('Firewall backend',output('iptables','--version')); rules=output('iptables','-S','INPUT'); field('Firewall INPUT',rules.splitlines()[0] if rules else 'UNKNOWN')
    field('Failed services',output('systemctl','--failed','--no-legend','--plain') or 'None reported / unavailable')
    say('Use deb-mag-check for active diagnostics.','Для активной диагностики: deb-mag-check.')

def check():
    heading('SYSTEM DIAGNOSTICS','ДИАГНОСТИКА СИСТЕМЫ')
    items=[('IPv4 default route',bool(output('ip','-4','route','show','default'))),
           ('DNS resolution',good('getent','ahostsv4','deb.debian.org',timeout=6)),
           ('HTTPS IPv4',good('curl','-4','-fsS','--connect-timeout','3','--max-time','8','-o','/dev/null','https://deb.debian.org/',timeout=10)),
           ('networkd',good('systemctl','is-active','--quiet','systemd-networkd.service')),
           ('resolved',good('systemctl','is-active','--quiet','systemd-resolved.service')),
           ('SSH config',good('sshd','-t')),('SSH service',good('systemctl','is-active','--quiet','ssh.service')),
           ('NTP synchronized',output('timedatectl','show','-p','NTPSynchronized','--value')=='yes'),
           ('APT/dpkg audit',good('dpkg','--audit') and not output('dpkg','--audit')),
           ('Swap active',bool(output('swapon','--show=NAME','--noheadings')))]
    try:
        s=load_fw(); check_firewall_live(4,s); check_firewall_live(6,s); fwok=True
    except (MagError,OSError,ValueError): fwok=False
    items.append(('Managed firewall INPUT/policies',fwok))
    failed=output('systemctl','--failed','--no-legend','--plain')
    items.append(('No failed services',good('systemctl','--failed','--no-legend','--plain') and not failed))
    for label,ok in items: say(('[OK] ' if ok else '[CHECK] ')+label,color='success' if ok else 'warning')
    if failed: print(failed)
    field('Root free MiB',shutil.disk_usage('/').free//1024**2)
    say('CHECK means unavailable or needs attention; this command changes nothing.','CHECK — недоступно или требует внимания; команда ничего не меняет.')
    return 0 if all(ok for _,ok in items) else 1

# -------- RC.3 administration --------
import tarfile
import shlex

FORWARD_FILE=P('/etc/sysctl.d/95-deb-mag-forwarding.conf')
TIME_FILE=P('/etc/systemd/timesyncd.conf.d/60-deb-mag.conf')
JOURNAL_FILE=P('/etc/systemd/journald.conf.d/60-deb-base.conf')
APT_FILE=P('/etc/apt/sources.list.d/debian.sources')

def select_menu(en,ru,rows):
    heading(en,ru)
    for i,(a,b) in enumerate(rows,1): say(f'{i}. {a}',f'{i}. {b}')
    say('0. Exit','0. Выход')
    s=ask('Select','Выбор','0')
    if not s.isdecimal() or not 0<=int(s)<=len(rows): raise MagError('Invalid option')
    return int(s)

def account_name(name):
    if not re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}',name): raise MagError('Invalid account/group name')
    return name

def local_user(name,root=False):
    account_name(name)
    try: u=pwd.getpwnam(name)
    except KeyError: raise MagError('User does not exist')
    if (u.pw_uid<1000 and not (root and name=='root')) or u.pw_uid>=60000 or u.pw_shell.endswith(('/nologin','/false')): raise MagError('System or non-login account protected')
    if not any(l.split(':',1)[0]==name for l in P('/etc/passwd').read_text().splitlines()): raise MagError('Not a local account')
    return u

def change_membership(user,group,add):
    u=local_user(user); account_name(group)
    try: g=grp.getgrnam(group)
    except KeyError: g=None
    if not g and (not add or group in ('sudo','docker')): raise MagError('Group missing; install/configure the corresponding service first' if group in ('sudo','docker') else 'Group does not exist')
    if g and g.gr_gid==u.pw_gid:
        if add: say('Already configured.','Уже настроено.'); return
        raise MagError('Cannot remove primary group')
    if g and (g.gr_gid in os.getgrouplist(user,u.pw_gid))==add:
        say('Already configured.','Уже настроено.'); return
    if group=='docker': say('Docker group grants root-equivalent access.','Группа docker даёт права, эквивалентные root.','warning')
    if not g: say('Group does not exist. Create it and add user?','Группа отсутствует. Создать и добавить пользователя?','warning')
    if not yes(f'{"Create group and add" if not g else "Add" if add else "Remove"} {user} / {group}?',f'{"Создать группу и добавить" if not g else "Добавить" if add else "Удалить"} {user} / {group}?'): return
    with lock():
        created=False
        try:
            if not g: run('groupadd','--',group); created=True
            run('usermod','-aG',group,'--',user) if add else run('gpasswd','-d',user,group)
        except BaseException:
            if created: run('groupdel','--',group,check=False)
            raise
    say('[OK] Re-login to apply group membership.','[OK] Войдите заново для применения групп.','success')

def users_setting():
    real_system()
    c=select_menu('USER MANAGEMENT','УПРАВЛЕНИЕ ПОЛЬЗОВАТЕЛЯМИ',[(a,b) for a,b in [('List users','Список пользователей'),('Change password','Сменить пароль'),('Create user','Создать пользователя'),('Delete user','Удалить пользователя'),('Add to sudo','Добавить в sudo'),('Remove from sudo','Удалить из sudo'),('Root SSH access','Доступ root по SSH'),('Add to group','Добавить в группу'),('Remove from group','Удалить из группы'),('User information','Информация о пользователе')]])
    if not c: return
    if c==1:
        for u in pwd.getpwall():
            if u.pw_uid==0 or 1000<=u.pw_uid<60000: print(u.pw_name,u.pw_uid,u.pw_dir,u.pw_shell)
        return
    if c==2:
        u=local_user(ask('Existing user','Существующий пользователь','root'),root=True)
        with lock():
            if subprocess.run(['/usr/bin/passwd','--',u.pw_name]).returncode: raise MagError('Password was not changed')
            log('PASSWORD UPDATED')
        say('[OK] Password changed.','[OK] Пароль изменён.','success'); return
    if c==7: return root_ssh_setting()
    user=account_name(ask('Username','Имя пользователя'))
    if c==3:
        try: pwd.getpwnam(user)
        except KeyError: pass
        else: raise MagError('User exists')
        choice=ask('sudo membership (yes/no)','Членство sudo (yes/no)','no').lower()
        if choice not in ('yes','no'): raise MagError('Invalid selection')
        admin=choice=='yes'
        if admin:
            try: grp.getgrnam('sudo')
            except KeyError: raise MagError('sudo group missing; configure sudo first')
        if not yes(f'Create {user}?','Создать пользователя?'): return
        with lock():
            run('useradd','-m','-U','-s','/bin/bash',*(['-G','sudo'] if admin else []),'--',user)
            if subprocess.run(['/usr/bin/passwd','--',user]).returncode:
                raise MagError('User created, password not set (locked); use Change password')
        return
    u=local_user(user,root=c==10)
    if c==10: print(run('id','--',user).stdout); print(run('passwd','-S',user).stdout); return
    if c==4:
        if user==os.environ.get('SUDO_USER') or good('pgrep','-u',str(u.pw_uid)): raise MagError('User has running processes or is the invoking administrator')
        remove=ask('Home directory (keep/delete)','Домашний каталог (keep/delete)','keep')
        if remove not in ('keep','delete'): raise MagError('Invalid selection')
        if remove=='delete' and u.pw_dir!='/home/'+user: raise MagError('Nonstandard home; delete manually')
        if yes(f'Delete {user}, home={remove}?','Удалить пользователя с выбранным режимом?'):
            with lock(): run('userdel',*(['-r'] if remove=='delete' else []),'--',user)
        return
    group='sudo' if c in (5,6) else ask('Group','Группа')
    change_membership(user,group,c in (5,8))

def ssh_values():
    if not SSHFILE.read_text().startswith('# Managed by deb-mag\n'): raise MagError('Unmanaged SSH configuration')
    return ssh_effective('root')

def ssh_port_profiles(profile, old_port, new_port):
    """Only the unrestricted TCP list is changed; scoped rules stay untouched."""
    interim=copy.deepcopy(profile)
    interim['tcp']=sorted(set(profile['tcp'])|{old_port,new_port})
    # Do not expose a previously restricted old port while staging.
    if old_port not in profile['tcp']: interim['tcp'].remove(old_port)
    final=copy.deepcopy(interim)
    if old_port!=new_port and old_port in final['tcp']: final['tcp'].remove(old_port)
    validate_fw(interim); validate_fw(final)
    return interim,final


def verify_ssh_listener(port):
    deadline=time.monotonic()+10
    while True:
        pid=output('systemctl','show','-p','MainPID','--value','ssh.service')
        listeners=run('ss','-H','-ltnp','sport','=',f':{port}').stdout
        if pid.isdecimal() and int(pid)>1 and re.search(r'\bpid='+pid+r'(?:,|\))',listeners): return
        if time.monotonic()>=deadline: raise MagError(f'SSH service is not listening on TCP {port}')
        time.sleep(0.25)


def ssh_apply(values):
    real_system(); old=SSHFILE.read_text(); current=ssh_values(); port=int(values.get('port',current['port']))
    if not 1<=port<=65535: raise MagError('Invalid SSH port')
    old_port=int(current['port']); port_changed=port!=old_port
    profile=load_fw()
    v={k:values.get(k,current[k]) for k in ('permitrootlogin','passwordauthentication','pubkeyauthentication')}
    if v['permitrootlogin'] not in ('yes','no','prohibit-password') or any(v[k] not in ('yes','no') for k in ('passwordauthentication','pubkeyauthentication')): raise MagError('Invalid SSH mode')
    if v['passwordauthentication']==v['pubkeyauthentication']=='no': raise MagError('No SSH authentication method enabled')
    changes={'Port':str(port),'PermitRootLogin':v['permitrootlogin'],'PasswordAuthentication':v['passwordauthentication'],'PubkeyAuthentication':v['pubkeyauthentication'],'AuthenticationMethods':'any'}
    text=old
    for k,val in changes.items():
        text,n=re.subn(r'(?mi)^'+k+r'\s+.*$',k+' '+val,text)
        if n!=1: raise MagError('Unexpected managed SSH directive: '+k)
    if text==old: say('Already configured.','Уже настроено.'); return
    runtime={}
    def check_port_change():
        if good('systemctl','is-active','--quiet','ssh.socket') or not good('systemctl','is-active','--quiet','ssh.service'): raise MagError('Expected active ssh.service, without socket activation')
        if ssh_ports()!=[old_port] or load_fw()!=profile: raise MagError('Firewall/SSH state changed; reopen command')
        if run('ss','-H','-ltn','sport','=',f':{port}').stdout.strip(): raise MagError(f'TCP port {port} is already listening')
        runtime.update(v4=check_firewall_live(4,profile),v6=check_firewall_live(6,profile))
    if port_changed:
        interim,final=ssh_port_profiles(profile,old_port,port)
        check_port_change()
        print(json_text({'firewall_before':profile,'firewall_after':final}))
        say('New SSH port will be allowed from any source in IPv4/IPv6; existing scoped rules remain unchanged.','Новый SSH-порт будет открыт для всех источников IPv4/IPv6; существующие ограниченные правила сохраняются.','warning')
    elif port not in profile['tcp']:
        say('SSH port is not unrestricted in firewall; verify scoped rules and console access.','SSH-порт не открыт для всех; проверьте ограниченные правила и доступ к консоли.','warning')
    print(changes); say('Keep console access; test a new SSH session.','Сохраните доступ к консоли, проверьте новый вход SSH.','warning')
    if not yes('Apply SSH configuration?','Применить SSH?'): return
    def action():
        if port_changed:
            for version,binary in ((4,'iptables-nft-restore'),(6,'ip6tables-nft-restore')):
                apply_input(binary,render_fw(interim,version),True)
                apply_input(binary,render_fw(final,version),True)
            # Persist the staged profile before changing the SSH listener.
            for version,binary,path in ((4,'iptables-nft-restore',V4FILE),(6,'ip6tables-nft-restore',V6FILE)):
                stage=render_fw(interim,version); atomic(path,stage,0o600); apply_input(binary,stage)
            atomic(FW,json_text(interim),0o600)
            check_firewall_live(4,interim); check_firewall_live(6,interim)
        atomic(SSHFILE,text,0o600); run('sshd','-t'); actual=ssh_effective('root')
        if any(actual.get(k)!=val for k,val in v.items()) or ssh_ports()!=[port]: raise MagError('Conflicting effective SSH configuration')
        run('systemctl','reload','ssh.service')
        verify_ssh_listener(port)
        if port_changed:
            for version,binary,path in ((4,'iptables-nft-restore',V4FILE),(6,'ip6tables-nft-restore',V6FILE)):
                rules=render_fw(final,version); atomic(path,rules,0o600); apply_input(binary,rules)
            atomic(FW,json_text(final),0o600)
            check_firewall_live(4,final); check_firewall_live(6,final)
    def precheck():
        if SSHFILE.read_text()!=old: raise MagError('SSH configuration changed')
        if port_changed: check_port_change()
    if port_changed:
        apply_change('ssh-firewall',[SSHFILE,FW,V4FILE,V6FILE],action,runtime,precheck)
    else:
        apply_change('ssh',[SSHFILE],action,precheck=precheck)

def root_ssh_setting():
    real_system(); field('Root SSH',ssh_values().get('permitrootlogin'))
    c=select_menu('ROOT SSH','SSH ДОСТУП ROOT',[('Allow','Разрешить'),('Keys only','Только ключи'),('Disable','Запретить')])
    if c: ssh_apply({'permitrootlogin':('yes','prohibit-password','no')[c-1],**({'pubkeyauthentication':'yes'} if c==2 else {})})

def ssh_keys(action):
    u=local_user(ask('Username','Имя пользователя','root'),root=True)
    home=P(u.pw_dir); folder=home/'.ssh'; path=folder/'authorized_keys'
    # Never follow user-controlled symlinks or write root-owned files in another account's home.
    if home.is_symlink() or folder.is_symlink() or path.is_symlink(): raise MagError('Symlink in SSH key path')
    def as_user(*args,data=None): return run('runuser','-u',u.pw_name,'--',*args,data=data)
    existing=as_user('cat',path).stdout if path.exists() else ''
    lines=existing.splitlines()
    if action=='show':
        for i,line in enumerate(lines,1): print(i,line)
        return
    if action=='add':
        key=ask('Public SSH key (one line)','Публичный SSH-ключ (одна строка)')
        if not re.fullmatch(r'(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(?:256|384|521)|sk-ssh-ed25519@openssh.com) [A-Za-z0-9+/=]+(?: [^\r\n]*)?',key): raise MagError('Invalid public key format')
        with tempfile.NamedTemporaryFile(mode='w') as f:
            f.write(key+'\n'); f.flush(); run('ssh-keygen','-l','-f',f.name)
        if key in lines: return
        lines.append(key)
    else:
        for i,line in enumerate(lines,1): print(i,line)
        n=ask('Line number','Номер строки')
        if not n.isdecimal() or not 1<=int(n)<=len(lines): raise MagError('Invalid key number')
        lines.pop(int(n)-1)
    if not yes('Save authorized keys?','Сохранить ключи?'): return
    with lock():
        as_user('mkdir','-p','-m','700',folder)
        # Execute as target account; no privileged traversal of user-controlled directories.
        as_user('python3','-c','import os,sys,tempfile; from pathlib import Path; p=Path(sys.argv[1]); os.umask(0o077); fd,t=tempfile.mkstemp(dir=p.parent); f=os.fdopen(fd,"w"); f.write(sys.stdin.read()); f.close(); os.replace(t,p)',path,data='\n'.join(lines)+('\n' if lines else ''))
    say('[OK] Keys saved.','[OK] Ключи сохранены.','success')

def ssh_setting():
    real_system(); v=ssh_values()
    for k in ('port','permitrootlogin','passwordauthentication','pubkeyauthentication'): field(k,v[k])
    c=select_menu('SSH CONFIGURATION','НАСТРОЙКА SSH',[('Change port','Изменить порт'),('Toggle password authentication','Вкл/выкл пароль'),('Toggle public key authentication','Вкл/выкл ключи'),('Root SSH access','Доступ root'),('Add public key','Добавить ключ'),('Remove public key','Удалить ключ'),('Show keys','Показать ключи'),('Show configuration','Показать настройки'),('Restart SSH','Перезапустить SSH')])
    if c==1: ssh_apply({'port':ask('Port','Порт',v['port'])})
    elif c in (2,3):
        k='passwordauthentication' if c==2 else 'pubkeyauthentication'; ssh_apply({k:'no' if v[k]=='yes' else 'yes'})
    elif c==4: root_ssh_setting()
    elif c in (5,6,7): ssh_keys({5:'add',6:'remove',7:'show'}[c])
    elif c==8: print(run('sshd','-T').stdout)
    elif c==9 and yes('Restart SSH?','Перезапустить SSH?'): run('sshd','-t'); run('systemctl','restart','ssh.service')

# Preserve legacy unrestricted port representation; scoped rules are optional.
_validate_fw_old=validate_fw
_render_fw_old=render_fw

def validate_fw(s):
    if not isinstance(s,dict) or set(s)-{'tcp','udp','rules','forward_policy'}: raise MagError('Invalid firewall state')
    _validate_fw_old({k:s[k] for k in ('tcp','udp')})
    if s.get('forward_policy','DROP') not in ('DROP','ACCEPT'): raise MagError('Invalid FORWARD policy')
    for r in s.get('rules',[]):
        if r!=make_rule(r['protocol'],r['port'],r['family'],r['source'],r['interface']): raise MagError('Invalid scoped rule')
    return s

def make_rule(proto,port,family,source='any',interface='any'):
    if proto not in ('tcp','udp') or family not in (4,6): raise MagError('Invalid protocol/family')
    parts=str(port).replace('-',':').split(':')
    if len(parts)>2 or not all(p.isdecimal() and 1<=int(p)<=65535 for p in parts) or int(parts[0])>int(parts[-1]): raise MagError('Invalid port/range')
    port=':'.join(str(int(p)) for p in parts)
    if source!='any':
        net=ipaddress.ip_network(source,strict=False)
        if net.version!=family: raise MagError('Source family mismatch')
        source=str(net)
    if interface!='any': iface_name(interface)
    return dict(protocol=proto,port=port,family=family,source=source,interface=interface)

def render_fw(s,version):
    validate_fw(s)
    text=_render_fw_old({k:s[k] for k in ('tcp','udp')},version)
    # The old renderer resolves validate_fw at runtime; simple state remains compatible.
    text=text.replace(':FORWARD DROP ',':FORWARD '+s.get('forward_policy','DROP')+' ')
    lines=[]
    for r in s.get('rules',[]):
        if r['family']!=version: continue
        p=r['protocol']; line='-A INPUT'
        if r['source']!='any': line+=' -s '+r['source']
        if r['interface']!='any': line+=' -i '+r['interface']
        lines.append(line+f' -p {p} -m {p} --dport {r["port"]} -j ACCEPT')
    return text.replace('COMMIT\n',''.join(x+'\n' for x in lines)+'COMMIT\n')

def apply_fw_profile(s,new):
    validate_fw(new)
    if not set(ssh_ports())<=set(new['tcp']): say('SSH port may become restricted or closed. Keep console access.','SSH-порт может стать ограниченным или закрытым. Сохраните доступ к консоли.','warning')
    if new==s: say('Already configured.','Уже настроено.'); return
    a=check_firewall_live(4,s); b=check_firewall_live(6,s)
    print(json_text(new)); say('INPUT rules do not block Docker-published ports.','INPUT не блокирует опубликованные порты Docker.','warning')
    if not yes('Apply firewall?','Применить firewall?'): return
    def action():
        for v,binary,path in ((4,'iptables-nft-restore',V4FILE),(6,'ip6tables-nft-restore',V6FILE)):
            text=render_fw(new,v); apply_input(binary,text,True); atomic(path,text,0o600); apply_input(binary,text)
            run('iptables-nft' if v==4 else 'ip6tables-nft','-w','5','-P','FORWARD',new.get('forward_policy','DROP'))
        atomic(FW,json_text(new),0o600); check_firewall_live(4,new); check_firewall_live(6,new)
    def precheck():
        if load_fw()!=s: raise MagError('Firewall state changed')
        check_firewall_live(4,s); check_firewall_live(6,s)
    apply_change('firewall',[FW,V4FILE,V6FILE],action,{'v4':a,'v6':b},precheck)

def forwarding(version,enabled):
    key='net.ipv4.ip_forward' if version==4 else 'net.ipv6.conf.all.forwarding'
    if version==6 and enabled and not load_net()['ipv6_enabled']: raise MagError('Enable IPv6 first')
    old={k:run('sysctl','-n',k).stdout.strip() for k in ('net.ipv4.ip_forward','net.ipv6.conf.all.forwarding','net.ipv6.conf.default.forwarding')}
    keys=[key]+(['net.ipv6.conf.default.forwarding'] if version==6 else [])
    new={k:str(int(enabled)) for k in keys}
    old={k:old[k] for k in keys}
    saved={}
    if FORWARD_FILE.exists():
        for line in FORWARD_FILE.read_text().splitlines():
            if '=' in line:
                k,v=map(str.strip,line.split('=',1))
                if k not in ('net.ipv4.ip_forward','net.ipv6.conf.all.forwarding','net.ipv6.conf.default.forwarding') or v not in ('0','1'): raise MagError('Unmanaged forwarding file')
                saved[k]=v
    saved.update(new)
    if not enabled and good('systemctl','is-active','--quiet','docker.service'): say('Disabling forwarding may break Docker networking.','Отключение forwarding может нарушить Docker.','warning')
    if not yes(f'Set IPv{version} forwarding={int(enabled)}?','Применить forwarding?'): return
    def action():
        atomic(FORWARD_FILE,''.join(f'{k} = {v}\n' for k,v in saved.items()))
        for k,v in new.items(): run('sysctl','-w',f'{k}={v}')
    apply_change('forwarding',[FORWARD_FILE],action,old)

# Display helpers: never used by render_fw, backups, diagnostics or command parsing.
FW_TARGET_COLORS={'ACCEPT':92, 'DROP':91, 'REJECT':91,
                  'MASQUERADE':95, 'DNAT':95, 'SNAT':95, 'REDIRECT':95,
                  'RETURN':96, 'LOG':95}

def fw_policy_color(value, enabled=None):
    return paint(value,FW_TARGET_COLORS.get(value,96),enabled)

def fw_rule_color(text, enabled=None):
    if enabled is None: enabled=color_enabled()
    if not enabled: return text
    result=[]
    for line in text.splitlines(keepends=True):
        # Preserve whitespace and quoted comments verbatim. Colour only option values.
        previous=None; chain_policy=False; pieces=[]
        for match in re.finditer(r"\s+|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s]+",line):
            token=match.group(0)
            if token.isspace(): pieces.append(token); continue
            code=None
            if chain_policy:
                code=FW_TARGET_COLORS.get(token); chain_policy=False
            elif previous in ('-P','-A','-I','-D','-N','-F','-X','--policy','--append','--new-chain'):
                code=96; chain_policy=previous in ('-P','--policy')
            elif previous in ('-j','--jump','-g','--goto'): code=FW_TARGET_COLORS.get(token,96)
            elif previous in ('-p','--protocol','-m','--match'): code=94
            elif previous in ('--dport','--sport','--dports','--sports','--destination-port','--source-port','--to-ports'): code=93
            elif previous in ('-s','-d','--source','--destination','--to-source','--to-destination'): code=33
            elif previous in ('-i','-o','--in-interface','--out-interface'): code=95
            pieces.append(paint(token,code,True) if code is not None else token)
            previous=token
        result.append(''.join(pieces))
    return ''.join(result)

def fw_profile_color(s, enabled=None):
    if enabled is None: enabled=color_enabled()
    text=json_text(s)
    if not enabled: return text
    # Keep the JSON layout readable; colour values by their meaning, not keys.
    lines=[]; port_array=False
    for line in text.splitlines(keepends=True):
        m=re.match(r'^(\s*)"(tcp|udp)": \[',line)
        if m: port_array=True
        if port_array:
            if re.match(r'^\s*\]',line): port_array=False
            elif re.match(r'^\s*\d+,?\s*$',line):
                line=re.sub(r'\d+',lambda x:paint(x[0],93,True),line)
        else:
            m=re.match(r'^(\s*"(protocol|port|source|interface|forward_policy)": )("[^"\n]*")(,?\s*)$',line)
            if m:
                value=json.loads(m[3]); key=m[2]
                code={'protocol':94,'port':93,'source':33,'interface':95}.get(key)
                if key=='forward_policy': code=FW_TARGET_COLORS.get(value,96)
                line=m[1]+paint(m[3],code,True)+m[4]
        if port_array and ']' in line: port_array=False
        lines.append(line)
    return ''.join(lines)

def fw_forwarding_color(value, enabled=None):
    if value=='1': return paint('ENABLED (1)',92,enabled)
    if value=='0': return paint('DISABLED (0)',90,enabled)
    return paint('UNKNOWN',93,enabled)

def firewall_setting():
    real_system(); s=load_fw()
    field('TCP',paint(', '.join(map(str,s['tcp'])) or '-',93)); field('UDP',paint(', '.join(map(str,s['udp'])) or '-',93))
    field('FORWARD policy',fw_policy_color(s.get('forward_policy','DROP')))
    field('IPv4 forwarding',fw_forwarding_color(output('sysctl','-n','net.ipv4.ip_forward')))
    field('IPv6 forwarding',fw_forwarding_color(output('sysctl','-n','net.ipv6.conf.all.forwarding')))
    c=select_menu('FIREWALL','МЕЖСЕТЕВОЙ ЭКРАН',[('Open port','Открыть порт'),('Close port','Закрыть порт'),('Show allowed ports','Разрешённые порты'),('Enable IPv4 forwarding','Включить IPv4 forwarding'),('Disable IPv4 forwarding','Выключить IPv4 forwarding'),('Enable IPv6 forwarding','Включить IPv6 forwarding'),('Disable IPv6 forwarding','Выключить IPv6 forwarding'),('FORWARD policy','Политика FORWARD'),('Show INPUT rules','Правила INPUT'),('Show FORWARD rules','Правила FORWARD'),('Show NAT rules','Правила NAT'),('Show all rules','Все правила'),('Restore default firewall','Восстановить исходные правила')])
    if not c: return
    if c in (4,5,6,7): return forwarding(4 if c<6 else 6,c in (4,6))
    if c==3: print(fw_profile_color(s),end=''); return
    if 9<=c<=12:
        for version,b in ((4,'iptables-nft'),(6,'ip6tables-nft')):
            sections={9:[('FILTER / INPUT',['-S','INPUT'])],10:[('FILTER / FORWARD',['-S','FORWARD'])],11:[('NAT',['-t','nat','-S'])],12:[('FILTER',['-S']),('NAT',['-t','nat','-S'])]}[c]
            for label,args in sections:
                print(paint(f'=== IPv{version} {label} ===',96))
                print(fw_rule_color(run(b,*args).stdout).rstrip('\n'))
                print()
        return
    new=copy.deepcopy(s)
    if c==8:
        val=ask('FORWARD policy DROP/ACCEPT','Политика FORWARD DROP/ACCEPT','DROP').upper()
        if val not in ('DROP','ACCEPT'): raise MagError('Invalid policy')
        new['forward_policy']=val
    elif c==13: new=copy.deepcopy(DEFAULT_FW)
    elif c==1:
        proto=ask('Protocol tcp/udp/both','Протокол tcp/udp/both','tcp'); port=ask('Port or range','Порт или диапазон'); fam=ask('Family 4/6/both','Семейство 4/6/both','both'); src=ask('Source CIDR or any','Источник CIDR или any','any'); iface=ask('Interface or any','Интерфейс или any','any')
        if proto not in ('tcp','udp','both') or fam not in ('4','6','both'): raise MagError('Invalid selection')
        if fam=='both' and src!='any': raise MagError('Select IPv4 or IPv6 for a specific source CIDR')
        for p in ('tcp','udp') if proto=='both' else (proto,):
            if fam=='both' and src==iface=='any' and port.isdecimal(): new[p]=parse_ports(' '.join(map(str,new[p]+[int(port)])))
            else:
                for v in (4,6) if fam=='both' else (int(fam),):
                    r=make_rule(p,port,v,src,iface)
                    if r not in new.setdefault('rules',[]): new['rules'].append(r)
    elif c==2:
        rows=[(p,n) for p in ('tcp','udp') for n in s[p]]+[('rules',r) for r in s.get('rules',[])]
        for i,r in enumerate(rows,1): print(i,r)
        n=ask('Rule number','Номер правила','0')
        if n=='0': return
        if not n.isdecimal() or not 1<=int(n)<=len(rows): raise MagError('Invalid rule number')
        p,r=rows[int(n)-1]; new[p].remove(r)
    apply_fw_profile(s,new)

def update_setting():
    real_system(); c=select_menu('SYSTEM UPDATE','ОБНОВЛЕНИЕ СИСТЕМЫ',[('Refresh package lists','Обновить списки'),('Show available updates','Доступные обновления'),('Upgrade packages','Обновить пакеты'),('Full upgrade','Полное обновление'),('Remove unused packages','Удалить ненужные пакеты'),('Clean APT cache','Очистить кеш APT'),('Check reboot required','Нужна ли перезагрузка'),('Show update history','История обновлений')])
    if c==2: print(run('apt','list','--upgradable').stdout); return
    if c==7: field('Reboot required marker', 'present' if P('/run/reboot-required').exists() else 'not present (not conclusive)'); print('Running kernel:',output('uname','-r')); print(output('ls','-1','/boot')); return
    if c==8: print(output('tail','-n','100','/var/log/apt/history.log')); return
    if not c: return
    args={1:('update',),3:('--no-remove','upgrade'),4:('dist-upgrade',),5:('autoremove',),6:('clean',)}[c]
    if c in (3,4,5): print(run('apt-get','-s',*args,timeout=120).stdout)
    if yes('Apply APT operation?','Выполнить операцию APT?'):
        with lock(): apt_action('-y',*args)

def service_setting():
    real_system(); c=select_menu('SYSTEM SERVICES','СИСТЕМНЫЕ СЛУЖБЫ',[('Running services','Активные службы'),('Failed services','Сбои служб'),('Service status','Статус службы'),('Start','Запустить'),('Stop','Остановить'),('Restart','Перезапустить'),('Enable autostart','Включить автозапуск'),('Disable autostart','Отключить автозапуск'),('Service logs','Журнал службы')])
    if not c: return
    if c in (1,2): print(run('systemctl','list-units','--type=service','--no-pager',*(['--state=running'] if c==1 else ['--failed']),display=True).stdout); return
    name=ask('Service name','Имя службы'); name=name if name.endswith('.service') else name+'.service'
    if not re.fullmatch(r'[A-Za-z0-9_.@:-]+\.service',name) or name.startswith('-'): raise MagError('Invalid service name')
    if output('systemctl','show','-p','LoadState','--value',name)!='loaded': raise MagError('Service not loaded')
    if c==3: print(run('systemctl','status','--no-pager',name,check=False,display=True).stdout); return
    if c==9: print(run('journalctl','-u',name,'-n','100','--no-pager',display=True).stdout); return
    verb={4:'start',5:'stop',6:'restart',7:'enable',8:'disable'}[c]
    say('May interrupt services or access.','Может прервать работу служб или доступ.','warning')
    if yes(f'{verb} {name}?','Выполнить операцию?'):
        with lock(): run('systemctl',verb,name,timeout=120)

def time_setting():
    real_system(); print(output('timedatectl')); c=select_menu('DATE & TIME','ДАТА И ВРЕМЯ',[('Show time','Показать время'),('Change timezone','Часовой пояс'),('Configure NTP servers','Серверы NTP'),('Enable NTP','Включить NTP'),('Disable NTP','Выключить NTP'),('Synchronize now','Запросить синхронизацию'),('Synchronization status','Статус синхронизации')])
    if not c or c==1: return
    if c==7: print(output('timedatectl','timesync-status') or output('timedatectl')); return
    if c==2:
        zone=ask('Timezone (e.g. Europe/Moscow)','Часовой пояс (Europe/Moscow)')
        if zone not in run('timedatectl','list-timezones').stdout.splitlines(): raise MagError('Unknown timezone')
        if yes('Apply timezone?','Применить часовой пояс?'):
            def action(): run('timedatectl','set-timezone',zone); atomic(P('/etc/timezone'),zone+'\n')
            apply_change('time',[P('/etc/localtime'),P('/etc/timezone')],action,capture_runtime('time'))
    elif c==3:
        servers=ask('NTP servers separated by spaces','NTP серверы через пробел').split()
        if not servers or len(servers)>8 or any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.:-]{0,252}',x) for x in servers): raise MagError('Invalid NTP servers')
        if yes('Apply NTP servers?','Применить серверы NTP?'):
            def action():
                atomic(TIME_FILE,'[Time]\nNTP='+' '.join(servers)+'\n')
                if good('systemctl','is-active','--quiet','systemd-timesyncd.service'): run('systemctl','restart','systemd-timesyncd.service')
            apply_change('time',[TIME_FILE],action,capture_runtime('time'))
    elif c in (4,5,6) and yes('Apply NTP operation?','Выполнить операцию NTP?'):
        with lock():
            if c==6: run('timedatectl','set-ntp','true'); run('systemctl','restart','systemd-timesyncd.service'); say('Synchronization requested; check status.','Синхронизация запрошена; проверьте статус.')
            else: run('timedatectl','set-ntp','true' if c==4 else 'false')

def disk_status():
    heading('STORAGE INFORMATION','ИНФОРМАЦИЯ О ДИСКАХ')
    for args in [('lsblk','-o','NAME,SIZE,TYPE,FSTYPE,UUID,MOUNTPOINTS'),('df','-hT'),('swapon','--show')]: print(run(*args).stdout)

def log_setting():
    real_system(); c=select_menu('SYSTEM LOGS','СИСТЕМНЫЕ ЖУРНАЛЫ',[('Journal size','Размер журнала'),('Recent messages','Последние сообщения'),('Errors this boot','Ошибки текущей загрузки'),('Set journal size/retention','Размер и срок хранения'),('Vacuum journal','Очистить старые журналы')])
    if c in (1,2,3): print(run('journalctl',*{1:['--disk-usage'],2:['-n','100','--no-pager'],3:['-b','-p','err','--no-pager']}[c]).stdout)
    elif c in (4,5):
        size=ask('Maximum MiB (1-16384)','Максимум МиБ (1-16384)','100'); days=ask('Retention days (1-3650)','Дней хранения (1-3650)','30')
        if not size.isascii() or not size.isdecimal() or not days.isascii() or not days.isdecimal() or not 1<=int(size)<=16384 or not 1<=int(days)<=3650: raise MagError(tr('Size: 1-16384 MiB; retention: 1-3650 days','Размер: 1-16384 МиБ; хранение: 1-3650 дней'))
        say('Active journal files may exceed the size limit; vacuum removes archived files.','Активные журналы могут превышать лимит; очистка удаляет архивные файлы.','warning')
        if c==4 and yes('Save journal limits?','Сохранить лимиты?'):
            def action(): atomic(JOURNAL_FILE,f'[Journal]\nStorage=persistent\nSystemMaxUse={size}M\nMaxRetentionSec={days}day\n'); run('systemctl','restart','systemd-journald.service')
            apply_change('journal',[JOURNAL_FILE],action)
        elif c==5 and yes('Permanently remove archived journals beyond limits?','Безвозвратно удалить старые журналы?'):
            with lock(): print(run('journalctl','--rotate',f'--vacuum-size={size}M',f'--vacuum-time={days}d',timeout=120).stdout)

_validate_net_old=validate_net
_render_net_old=render_network

def route_record(dest,gateway,metric):
    net=ipaddress.ip_network(dest,strict=False); gw=ipaddress.ip_address(gateway)
    if net.prefixlen==0 or net.version!=gw.version or gw.is_unspecified or gw.is_multicast or not str(metric).isdecimal() or not 0<=int(metric)<=4294967295: raise MagError('Invalid route; default route belongs to IPv4/IPv6 settings')
    return {'destination':str(net),'gateway':str(gw),'metric':int(metric)}

def validate_net(s):
    clean=copy.deepcopy(s)
    for name,p in clean.get('interfaces',{}).items():
        routes=p.pop('routes',[])
        if not isinstance(routes,list) or any(r!=route_record(r['destination'],r['gateway'],r['metric']) for r in routes): raise MagError('Invalid route state')
    _validate_net_old(clean); return s

def render_network(s,name=None):
    validate_net(s); clean=copy.deepcopy(s)
    for p in clean['interfaces'].values(): p.pop('routes',None)
    text=_render_net_old(clean,name)
    for r in s['interfaces'].get(name,{}).get('routes',[]):
        if ipaddress.ip_network(r['destination']).version==6 and not s['ipv6_enabled']: continue
        text+=f'\n[Route]\nDestination={r["destination"]}\nGateway={r["gateway"]}\nMetric={r["metric"]}\n'
    return text

def check_managed_routes(old,new):
    wanted=[]
    for name in set(old['interfaces'])|set(new['interfaces']):
        if output('cat',f'/sys/class/net/{name}/carrier')!='1': continue
        before=old['interfaces'].get(name,{}).get('routes',[])
        after=new['interfaces'].get(name,{}).get('routes',[])
        for r in before+after:
            version=ipaddress.ip_network(r['destination']).version
            if version==6 and not new['ipv6_enabled']: continue
            item=(name,version,r,r in after)
            if item not in wanted: wanted.append(item)
    if not wanted: return
    deadline=time.monotonic()+15
    while True:
        missing=[]
        for name,version,r,present in wanted:
            actual=json.loads(run('ip','-j',f'-{version}','route','show','dev',name).stdout or '[]')
            match=any(x.get('dst') not in (None,'default') and ipaddress.ip_network(x['dst'],strict=False)==ipaddress.ip_network(r['destination']) and x.get('gateway')==r['gateway'] and int(x.get('metric',0))==r['metric'] for x in actual)
            if match!=present: missing.append(f'{name}: {r["destination"]}')
        if not missing: return
        if time.monotonic()>=deadline: raise MagError('Static route state not applied: '+', '.join(missing))
        time.sleep(1)

def route_setting():
    old=network_ready(); print(output('ip','-4','route')); print(output('ip','-6','route'))
    c=select_menu('STATIC ROUTES','СТАТИЧЕСКИЕ МАРШРУТЫ',[('Show routes','Показать маршруты'),('Add persistent route','Добавить маршрут'),('Remove managed route','Удалить маршрут')])
    if c<2: return
    iface=choose_link(); new=copy.deepcopy(old); p=new['interfaces'].setdefault(iface,{})
    rows=p.setdefault('routes',[])
    if c==2:
        r=route_record(ask('Destination CIDR','Сеть CIDR'),ask('Gateway','Шлюз'),ask('Metric','Метрика','100'))
        if r in rows: say('Already configured.','Уже настроено.'); return
        if ipaddress.ip_network(r['destination']).version==6 and not new['ipv6_enabled']: raise MagError('Enable IPv6 first')
        rows.append(r)
    else:
        for i,r in enumerate(rows,1): print(i,r)
        n=ask('Route number','Номер маршрута','0')
        if n=='0': return
        if not n.isdecimal() or not 1<=int(n)<=len(rows): raise MagError('Invalid route number')
        rows.pop(int(n)-1)
    print(json_text(new));
    if yes('Apply routes?','Применить маршруты?'): apply_network(old,new)

def apt_setting():
    real_system(); print(APT_FILE.read_text()); c=select_menu('APT REPOSITORIES','РЕПОЗИТОРИИ APT',[('Show repositories','Показать репозитории'),('Change Debian mirror','Изменить зеркало Debian'),('Configure components','Компоненты репозитория'),('Restore default Debian sources','Вернуть стандартные источники')])
    if c<2: return
    old=APT_FILE.read_text(); text=old
    if c==2:
        url=ask('Official Debian mirror HTTPS URL','HTTPS URL зеркала Debian')
        if not re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]+)?/[A-Za-z0-9_./-]*',url): raise MagError('Invalid HTTPS mirror')
        text,n=re.subn(r'(?m)^URIs: (?!https://security\.debian\.org/).+$','URIs: '+url.rstrip('/')+'/',text)
        if n!=1: raise MagError('Unexpected Debian source structure')
    elif c==3:
        components=ask('Components (main contrib non-free non-free-firmware)','Компоненты','main contrib non-free non-free-firmware').split()
        if 'main' not in components or not set(components)<={'main','contrib','non-free','non-free-firmware'}: raise MagError('Invalid components')
        text=re.sub(r'(?m)^Components: .+$','Components: '+' '.join(dict.fromkeys(components)),text)
    else: text='Types: deb\nURIs: https://deb.debian.org/debian/\nSuites: trixie trixie-updates\nComponents: main contrib non-free non-free-firmware\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n\nTypes: deb\nURIs: https://security.debian.org/debian-security/\nSuites: trixie-security\nComponents: main contrib non-free non-free-firmware\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n'
    print(text)
    if text!=old and yes('Save Debian sources and update lists?','Сохранить источники и обновить списки?'):
        def action(): atomic(APT_FILE,text); apt_action('update')
        apply_change('apt',[APT_FILE],action)

# -------- manual configuration archives (RC.6) --------
MANUAL_DIR=P('/root')
MANUAL_LIMIT=64*1024**2

def manual_archive_paths():
    return [CONFIG,NETDIR,DNSFILE,IPV6FILE,FORWARD_FILE,SSHFILE,V4FILE,V6FILE,FSTAB,P('/etc/hostname'),P('/etc/hosts'),P('/etc/localtime'),P('/etc/timezone'),P('/etc/locale.conf'),TIME_FILE,JOURNAL_FILE,APT_FILE,DOCKER_CONF]

def manual_archives():
    return sorted((p for p in MANUAL_DIR.glob('deb-mag-config-*.tar.gz') if p.is_file() and not p.is_symlink()),reverse=True)

def read_manual_archive(path):
    """No extract/extractall: archive names never become arbitrary destination paths."""
    import gzip, io
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as raw:
        info=os.fstat(raw.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode & 0o077:
            raise MagError('Use a trusted root-owned regular archive with permissions 600')
        if info.st_size>MANUAL_LIMIT: raise MagError('Archive too large')
        with gzip.GzipFile(fileobj=raw) as gz: data=gz.read(MANUAL_LIMIT+1)
    if len(data)>MANUAL_LIMIT: raise MagError('Uncompressed archive too large')
    files={}; seen=set()
    with tarfile.open(fileobj=io.BytesIO(data),mode='r:') as archive:
        for member in archive:
            name=member.name; parts=name.split('/')
            if not name or name.startswith('/') or any(p in ('','..','.') for p in parts) or name in seen or len(seen)>=4096:
                raise MagError('Unsafe or duplicate archive path')
            seen.add(name)
            if member.isdir(): continue
            if member.isfile():
                if member.size>4*1024**2: raise MagError('Archive member too large')
                files[P('/')/name]=archive.extractfile(member).read()
            elif member.issym() and name=='etc/localtime':
                # Timezone is reconstructed from /etc/timezone, not from an arbitrary link.
                continue
            else: raise MagError('Unsupported archive member: '+name)
    return files

def manual_plan(files):
    """Build only known configuration groups; disk UUIDs and host credentials are not imported."""
    plans=[]
    def required(paths):
        if not all(p in files for p in paths): raise MagError('Incomplete manual archive: '+', '.join(str(p) for p in paths if p not in files))
        return {p:files[p] for p in paths}
    def group(kind, entries, runtime=None): plans.append((kind,entries,runtime or {}))
    # SSH and firewall are a single group, even when only one differs.
    if any(p in files for p in (FW,SSHFILE,V4FILE,V6FILE)):
        entries=required((FW,SSHFILE,V4FILE,V6FILE)); profile=validate_fw(json.loads(entries[FW]))
        if not entries[SSHFILE].startswith(b'# Managed by deb-mag\n'): raise MagError('Unmanaged archived SSH config')
        for v,p in ((4,V4FILE),(6,V6FILE)):
            if normalized_rules(entries[p].decode())!=normalized_rules(render_fw(profile,v)): raise MagError('Archived firewall configuration mismatch')
        group('ssh-firewall',entries,{'v4':render_fw(profile,4),'v6':render_fw(profile,6)})
    if NET in files:
        state=validate_net(json.loads(files[NET])); entries={NET:files[NET],DEFAULT_NET:render_network(state),DNSFILE:render_dns(state),IPV6FILE:render_ipv6(state)}
        for name in state['interfaces']: entries[profile_path(name)]=render_network(state,name)
        for p,v in entries.items():
            if p!=NET and (p not in files or files[p]!=v.encode()): raise MagError('Archived network configuration mismatch: '+str(p))
        disabled='0' if state['ipv6_enabled'] else '1'
        group('network',entries,{'ipv6':{'all':disabled,'default':disabled}})
    if FORWARD_FILE in files:
        values={}
        allowed={'net.ipv4.ip_forward','net.ipv6.conf.all.forwarding','net.ipv6.conf.default.forwarding'}
        for line in files[FORWARD_FILE].decode().splitlines():
            if not line.strip() or line.lstrip().startswith('#'): continue
            k,sep,v=line.partition('='); k=k.strip(); v=v.strip()
            if not sep or k not in allowed or v not in ('0','1') or k in values: raise MagError('Invalid archived forwarding configuration')
            values[k]=v
        group('forwarding',{FORWARD_FILE:files[FORWARD_FILE]},values)
    host=P('/etc/hostname'); hosts=P('/etc/hosts')
    if host in files:
        entries=required((host,hosts)); name=files[host].decode().strip()
        if not re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?',name): raise MagError('Invalid archived hostname')
        group('hostname',entries,{'hostname':name})
    if MENU in files:
        menu=json.loads(files[MENU]); language=menu.get('language')
        if language not in ('en','ru'): raise MagError('Invalid archived menu language')
        names=[c['name'] for g in menu['groups'] for c in g['commands']]
        if len(names)!=30 or set(names)!=set(COMMANDS)|{'deb-mag-version'}: raise MagError('Invalid archived menu commands')
        locale=P('/etc/locale.conf'); entries={MENU:files[MENU],locale:'LANG='+('en_US.UTF-8' if language=='en' else 'ru_RU.UTF-8')+'\n'}
        # The old exporter omitted locale.conf; regenerate the managed locale from the menu.
        if CONFIG/'config.conf' in files: entries[CONFIG/'config.conf']=files[CONFIG/'config.conf']
        group('language',entries)
    timezone_path=P('/etc/timezone')
    if timezone_path in files:
        zone=files[timezone_path].decode().strip()
        if not re.fullmatch(r'[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*',zone) or not (P('/usr/share/zoneinfo')/zone).is_file(): raise MagError('Invalid archived timezone')
        entries={timezone_path:files[timezone_path],P('/etc/localtime'):('link','/usr/share/zoneinfo/'+zone)}
        if TIME_FILE in files: entries[TIME_FILE]=files[TIME_FILE]
        group('time',entries,{'timezone':zone})
    for kind,p in (('journal',JOURNAL_FILE),('apt',APT_FILE),('docker',DOCKER_CONF)):
        if p in files:
            if kind=='docker' and not installed_package('docker-ce'):
                say('Docker not installed; archived daemon.json skipped.','Docker не установлен; daemon.json пропущен.','warning'); continue
            if kind=='docker' and not isinstance(json.loads(files[p]),dict): raise MagError('Invalid archived Docker configuration')
            group(kind,{p:files[p]})
    return plans

def manual_restore(path):
    # Caller holds the common lock. All archive reads and validation precede mutation.
    plans=manual_plan(read_manual_archive(path))
    if not plans: raise MagError('No supported configuration in archive')
    say('Only trusted backups. Disk UUIDs/fstab, swap files, user accounts, passwords, SSH keys and Docker data are not restored.','Только доверенные архивы. UUID/fstab, swap-файлы, учётные записи, пароли, SSH-ключи и данные Docker не восстанавливаются.','warning')
    for i,(kind,entries,_) in enumerate(plans,1): print(f'{i}. {kind} ({len(entries)} files)')
    c=ask('Category number, all or 0','Номер категории, all или 0','0').lower()
    if c=='0': return
    if c!='all':
        if not c.isdecimal() or not 1<=int(c)<=len(plans): raise MagError('Invalid category')
        plans=[plans[int(c)-1]]
    for kind,entries,rt in plans:
        if kind=='ssh-firewall':
            profile=load_fw(); check_firewall_live(4,profile); check_firewall_live(6,profile)
            if good('systemctl','is-active','--quiet','ssh.socket') or not good('systemctl','is-active','--quiet','ssh.service'): raise MagError('Expected active ssh.service')
        if kind=='network':
            old=network_ready(); verify_network_files(old)
            new=validate_net(json.loads(entries[NET]))
            if set(new['interfaces'])-set(links()): raise MagError('Archived network interface does not exist on this server')
            for n in links(): managed_link(n)
            for p in NETDIR.glob('10-deb-mag-*.network'):
                if p not in entries: entries[p]=None
        if kind=='language':
            with tempfile.NamedTemporaryFile() as f:
                f.write(entries[MENU]); f.flush()
                run('bash','-c','source "$1"; mag_validate_menu "$2"','bash',HOME/'common.sh',f.name)
        if kind=='docker' and not good('systemctl','is-active','--quiet','docker.service'): raise MagError('Start Docker before restoring its configuration')
        for p in entries: print(f'  {kind}: {p}')
    say('Network/SSH restore may disconnect you. Use the local console.','Восстановление сети/SSH может отключить соединение. Используйте консоль.','warning')
    if not yes('Restore selected archive configuration?','Восстановить выбранную конфигурацию архива?'): return
    snapshots=[]; attempted=[]
    try:
        for kind,entries,rt in plans:
            token=backup_files(entries,kind,capture_runtime(kind)); snapshots.append((token,kind,entries,rt))
        for token,kind,entries,rt in snapshots:
            attempted.append(token)
            for p,value in entries.items():
                if value is None: p.unlink(missing_ok=True)
                elif isinstance(value,tuple): p.unlink(missing_ok=True); p.symlink_to(value[1])
                else:
                    mode=0o600 if p.is_relative_to(CONFIG) or p in (SSHFILE,V4FILE,V6FILE,DOCKER_CONF) else 0o644
                    atomic(p,value,mode)
            activate_restored({'kind':kind,'runtime':rt})
            if kind=='network':
                new=load_net(); check_network_addresses(old,new); check_managed_routes(old,new)
        for token,_,_,_ in snapshots: state_tx(token,'restored')
    except BaseException as error:
        failures=[]
        for token in reversed(attempted):
            try: rollback_snapshot(token)
            except BaseException as exc:
                state_tx(token,'recovery-needed'); failures.append(str(exc))
        for token,_,_,_ in snapshots:
            if token not in attempted: state_tx(token,'not-applied')
        if failures: raise MagError(f'Archive restore failed: {error}; rollback failed: {failures}') from error
        raise
    prune_backups(); log('RESTORE MANUAL ARCHIVE')
    say('[OK] Configuration restored.','[OK] Настройки восстановлены.','success')


def deb_mag_backup():
    real_system(); heading('CONFIGURATION EXPORT','ЭКСПОРТ КОНФИГУРАЦИИ')
    say('Root-only archive; may contain private configuration. Not a full system or Docker backup.','Архив только для root; может содержать приватные настройки. Не полный бэкап ОС или Docker.','warning')
    dest=MANUAL_DIR/('deb-mag-config-'+time.strftime('%Y%m%d-%H%M%SZ',time.gmtime())+'-'+secrets.token_hex(3)+'.tar.gz')
    paths=manual_archive_paths()
    if not yes(f'Create {dest}?','Создать архив конфигурации?'): return
    with lock():
        fd=os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        try:
            with os.fdopen(fd,'wb') as out, tarfile.open(fileobj=out,mode='w:gz') as archive:
                for p in paths:
                    if p.exists() or p.is_symlink(): archive.add(p,arcname=str(p).lstrip('/'))
        except BaseException: dest.unlink(missing_ok=True); raise
    print(dest)


COMMANDS={
 'deb-mag-status':(status,'Show system information','Показать информацию о системе'),
 'deb-mag-check':(check,'Run read-only diagnostics','Диагностика системы'),
 'hostname-setting':(hostname_setting,'Change hostname','Изменить имя сервера'),
 'language-setting':(language_setting,'Change system locale and menu language','Изменить язык системы и меню'),
 'swap-setting':(swap_setting,'Add or remove an extra managed swapfile','Добавить или удалить дополнительный swap-файл'),
 'ipv4-setting':(ipv4_setting,'Configure IPv4 / DHCP','Настроить IPv4 / DHCP'),
 'ipv4-status':(ipv4_status,'Show IPv4 status','Показать IPv4'),
 'ipv6-setting':(ipv6_setting,'Configure static/automatic IPv6','Настроить статический/автоматический IPv6'),
 'ipv6-on':(lambda:ipv6_toggle(True),'Enable IPv6','Включить IPv6'),
 'ipv6-off':(lambda:ipv6_toggle(False),'Disable IPv6','Отключить IPv6'),
 'ipv6-status':(ipv6_status,'Show IPv6 status','Показать IPv6'),
 'dns-setting':(dns_setting,'Configure DNS','Настроить DNS'),
 'ssh-setting':(ssh_setting,'Configure SSH authentication and port','Настроить SSH и порт'),
 'firewall-setting':(firewall_setting,'Manage base firewall ports','Управлять портами firewall'),
 'users-setting':(users_setting,'Manage users','Управление пользователями'),
 'deb-mag-restore':(restore_setting,'Restore configuration','Восстановить настройки'),
 'docker-install':(docker_install,'Install Docker CE','Установить Docker CE'),
 'docker-setting':(docker_setting,'Configure Docker','Настроить Docker'),
 'docker-status':(docker_status,'Docker status','Состояние Docker'),
 'docker-update':(docker_update,'Update Docker CE','Обновить Docker CE'),
 'docker-uninstall':(docker_uninstall,'Remove Docker CE packages','Удалить пакеты Docker CE'),
 'update-setting':(update_setting,'System updates','Обновления системы'),
 'service-setting':(service_setting,'Manage services','Управление службами'),
 'time-setting':(time_setting,'Date and time','Дата и время'),
 'disk-status':(disk_status,'Storage information','Информация о дисках'),
 'log-setting':(log_setting,'Manage logs','Управление журналами'),
 'route-setting':(route_setting,'Manage routes','Маршруты'),
 'apt-setting':(apt_setting,'Manage repositories','Репозитории'),
 'deb-mag-backup':(deb_mag_backup,'Backup configuration','Архив конфигурации'),
}

def main(argv):
    if not argv: raise MagError('Missing command')
    name,*args=argv
    if name not in COMMANDS: raise MagError('Unknown command')
    fn,en,ru=COMMANDS[name]
    if args in (['--help'],['-h']): print(name+' — '+tr(en,ru)); return 0
    if args==['--version']: print((HOME/'VERSION').read_text().strip()); return 0
    if args: raise MagError('Unknown arguments; use --help')
    return fn() or 0

if __name__=='__main__':
    try: sys.exit(main(sys.argv[1:]))
    except (MagError,OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired,tarfile.TarError,EOFError) as e:
        say('[ERROR] '+str(e),color='error'); sys.exit(1)
    except KeyboardInterrupt:
        say('\nCancelled / Отменено',color='warning'); sys.exit(130)
