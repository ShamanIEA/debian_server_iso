#!/usr/bin/env python3
"""Change only the installer VT assignments in a gzip/newc initrd.
No filesystem extraction, device nodes or hard links are recreated on the builder.
Unrecognised formats and layouts fail before ISO output is produced.
"""
import gzip
import re
import stat
import subprocess
import sys
from pathlib import Path

LOG = b'tty4::respawn:/usr/bin/tail -f /var/log/syslog'
NEW_LOG = LOG.replace(b'tty4', b'tty1', 1)
ANCHOR = re.compile(rb'(?m)^for cons in \$consoles[ \t]*\n[ \t]*do[ \t]*\n[ \t]*echo "/dev/\$cons " >> /var/run/console-devices[ \t]*$')
HOOK = b'''# Debian13-Base: keep the live log on VT1, run the installer on VT4.
# Map only the local virtual console; leave serial console names alone.
if [ "$preferred" = tty1 ]; then
    preferred=tty4
fi
consoles=$(printf '%s\\n' "$consoles" | sed 's/^tty1$/tty4/' | awk '!seen[$0]++')
'''
SWITCH = b'''# Return to the live log on local video installations, if chvt is available.
if [ "$preferred" = tty4 ] && command -v chvt >/dev/null 2>&1; then
    chvt 1 || :
fi
'''


def require(condition, message):
    if not condition:
        raise ValueError(message)


def records(raw):
    pos = 0
    while True:
        start = pos
        header = raw[pos:pos+110]
        require(len(header) == 110 and header[:6] in (b'070701', b'070702'), 'Expected newc/CRC cpio header')
        fields = [int(header[i:i+8], 16) for i in range(6,110,8)]
        size, namesize = fields[6], fields[11]
        pos += 110
        require(namesize > 0 and pos+namesize <= len(raw), 'Invalid cpio name')
        name = raw[pos:pos+namesize]
        require(name.endswith(b'\0') and b'\0' not in name[:-1], 'Invalid cpio name terminator')
        path = name[:-1].removeprefix(b'./')
        pos = (pos+namesize+3)&~3
        require(pos+size <= len(raw), 'Truncated cpio data')
        data = raw[pos:pos+size]
        pos = (pos+size+3)&~3
        require(pos <= len(raw), 'Truncated cpio padding')
        yield path, header, fields, name, data, raw[start:pos]
        if path == b'TRAILER!!!':
            require(not any(raw[pos:]), 'Unexpected data after cpio trailer (multiple archives unsupported)')
            return


def replace_record(header, fields, name, data):
    fields = fields.copy()
    require(stat.S_ISREG(fields[1]) and fields[4] == 1, 'Expected a regular non-hardlinked configuration file')
    fields[6] = len(data)
    if header[:6] == b'070702': fields[12] = sum(data) & 0xffffffff
    record = header[:6] + b''.join(f'{v:08x}'.encode() for v in fields) + name
    record += b'\0' * (-len(record)%4)
    record += data
    return record + b'\0' * (-len(record)%4)


def patch_reopen(data):
    require(len(list(ANCHOR.finditer(data))) == 1, 'Unexpected rootskel console selection layout')
    require(b'echo "$cons::respawn:/sbin/debian-installer"' in data, 'Missing dynamic installer entry')
    require(data.count(b'kill -HUP 1') == 1, 'Unexpected rootskel init reload layout')
    data = ANCHOR.sub(lambda m: HOOK + b'\n' + m[0], data)
    # Insert before init reload, not after it: default active VT remains the log.
    data, count = re.subn(rb'(?m)^([ \t]*)kill -HUP 1[ \t]*$', lambda m: SWITCH+m[1]+b'kill -HUP 1', data)
    require(count==1, 'Expected exactly one init reload line')
    subprocess.run(['sh','-n'], input=data, check=True)
    return data


def patch(raw):
    entries = list(records(raw))
    inittabs = [r for r in entries if r[0] == b'etc/inittab']
    require(len(inittabs)==1, 'Expected exactly one /etc/inittab')
    scripts = [r for r in entries if r[0] in (b'sbin/reopen-console', b'sbin/reopen-console-linux', b'usr/sbin/reopen-console', b'usr/sbin/reopen-console-linux') and stat.S_ISREG(r[2][1]) and ANCHOR.search(r[4])]
    require(len(scripts)==1, 'Expected exactly one rootskel reopen-console script')
    i, s = inittabs[0], scripts[0]
    require(i[4].count(LOG)==1 and NEW_LOG not in i[4], 'Unexpected original logging VT')
    require(b'tty2::askfirst:' in i[4] and b'tty3::askfirst:' in i[4], 'Missing original diagnostic shells')
    require(not re.search(rb'(?m)^tty1::', i[4]), 'TTY1 already explicitly allocated')
    changed = {i[0]: i[4].replace(LOG,NEW_LOG), s[0]: patch_reopen(s[4])}
    result = b''.join(replace_record(r[1],r[2],r[3],changed[r[0]]) if r[0] in changed else r[5] for r in entries)
    result += b'\0'*(-len(result)%512)
    after = list(records(result))
    require(len(after)==len(entries), 'Archive entry count changed')
    for a,b in zip(entries,after):
        require(a[0]==b[0], 'Archive order changed')
        if a[0] not in changed:
            require(a[5]==b[5], f'Unexpected modification: {a[0]!r}')
        else:
            require(a[2][:6]==b[2][:6] and a[2][7:12]==b[2][7:12] and b[4]==changed[a[0]], 'Configuration metadata mismatch')
    return result, tuple(p.decode() for p in changed)


def main(src,dst):
    blob=Path(src).read_bytes()
    require(blob[:3]==b'\x1f\x8b\x08', 'Expected gzip initrd; not changing compression format')
    patched,changed=patch(gzip.decompress(blob))
    level={2:9,4:1}.get(blob[8],6)
    compressed=gzip.compress(patched,compresslevel=level,mtime=0)
    require(gzip.decompress(compressed)==patched, 'Gzip verification failed')
    Path(dst).write_bytes(compressed)
    print('Installer VT patch: '+', '.join(changed),flush=True)
    print(f'initrd.gz: {len(blob)} -> {len(compressed)} bytes (gzip level {level})',flush=True)

if __name__=='__main__':
    if len(sys.argv)!=3: raise SystemExit('usage: patch-initrd.py ORIGINAL OUTPUT')
    main(*sys.argv[1:])
