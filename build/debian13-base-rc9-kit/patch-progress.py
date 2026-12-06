#!/usr/bin/env python3
"""Append two display files, replace only RC7/8 tty1 tail command."""
import gzip
import importlib.util
import stat
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('cpio',ROOT/'patch-initrd.py')
c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)

def add_record(magic,name,data,ino,mode):
    name=name+b'\0'
    fields=[ino,mode,0,0,1,0,len(data),0,0,0,0,len(name),sum(data)&0xffffffff if magic==b'070702' else 0]
    result=magic+b''.join(f'{v:08x}'.encode() for v in fields)+name
    result+=b'\0'*(-len(result)%4)+data
    return result+b'\0'*(-len(result)%4)

def patch(raw):
    entries=list(c.records(raw)); by={r[0]:r for r in entries}
    c.require(len([r for r in entries if r[0]==b'etc/inittab'])==1,'Duplicate inittab')
    r=by[b'etc/inittab']; old=c.NEW_LOG
    c.require(r[4].count(old)==1 and b'tty2::askfirst:' in r[4] and b'tty3::askfirst:' in r[4],'Unexpected RC8 inittab')
    c.require(any(c.HOOK in e[4] for e in entries if stat.S_ISREG(e[2][1]) and b'reopen-console' in e[0]),'Missing tested VT4 mapping')
    c.require(b'usr/bin' in by and stat.S_ISDIR(by[b'usr/bin'][2][1]),'Expected usr/bin directory')
    new=r[4].replace(old,b'tty1::respawn:/usr/bin/deb-base-ui')
    result=[]; ino=max(e[2][0] for e in entries)+1
    for e in entries:
        if e[0]==b'etc/inittab': result.append(c.replace_record(e[1],e[2],e[3],new))
        elif e[0]==b'TRAILER!!!':
            for name,src,mode in [(b'usr/bin/deb-base-ui','progress.sh',0o100755),(b'usr/bin/deb-base-ui.awk','progress.awk',0o100644)]:
                c.require(name not in by,'UI already present')
                result.append(add_record(e[1][:6],name,(ROOT/'installer'/src).read_bytes(),ino,mode));ino+=1
            result.append(e[5])
        else: result.append(e[5])
    blob=b''.join(result);blob+=b'\0'*(-len(blob)%512)
    after={r[0]:r for r in c.records(blob)}
    c.require(len(after)==len(by)+2,'Unexpected archive entries')
    for key in by:
        if key!=b'etc/inittab': c.require(by[key][5]==after[key][5],f'Changed protected initrd entry {key!r}')
    return blob

def main(src,dst):
    original=Path(src).read_bytes(); assert original[:3]==b'\x1f\x8b\x08'
    raw=patch(gzip.decompress(original)); out=gzip.compress(raw,compresslevel=9,mtime=0)
    assert gzip.decompress(out)==raw
    Path(dst).write_bytes(out)
    print('RC9 initrd: tty1 display only; original VT4 mapping and all other entries preserved')

if __name__=='__main__': main(*sys.argv[1:])
