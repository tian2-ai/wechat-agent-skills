#!/usr/bin/python3
"""Private read-only SQLCipher snapshot. Never opens source files through SQLite.
WAL commits/checksums follow https://www.sqlite.org/fileformat2.html#wal_format.
"""
from contextlib import closing
import hashlib,hmac,json,os,sqlite3,struct,tempfile,time
from pathlib import Path
from Crypto.Cipher import AES
PAGE=4096

def checksum(data, order, state=(0,0)):
    words=struct.unpack(order+str(len(data)//4)+'I',data)
    a,b=state
    for i in range(0,len(words),2):
        a=(a+words[i]+b)&0xffffffff
        b=(b+words[i+1]+a)&0xffffffff
    return a,b

def committed_frames(wal):
    if not wal:return [],0
    if len(wal)<32:raise ValueError('truncated WAL header')
    magic,version,pagesize=struct.unpack('>III',wal[:12])
    if magic not in (0x377f0682,0x377f0683) or pagesize!=PAGE:raise ValueError('unsupported WAL')
    order='<' if magic==0x377f0682 else '>'
    state=checksum(wal[:24],order)
    if state!=struct.unpack('>II',wal[24:32]):raise ValueError('WAL header checksum failed')
    frames=[];committed=0;size=0
    for pos in range(32,len(wal)-24-PAGE+1,24+PAGE):
        head=wal[pos:pos+24];page=wal[pos+24:pos+24+PAGE]
        if head[8:16]!=wal[16:24]:break # preallocated stale tail
        pgno,dbsize=struct.unpack('>II',head[:8])
        state=checksum(head[:8]+page,order,state)
        if state!=struct.unpack('>II',head[16:24]):break # incomplete/uncommitted tail
        if not 0<pgno<=10000000:raise ValueError('invalid WAL page')
        frames.append((pgno,page))
        if dbsize:committed=len(frames);size=dbsize
    return frames[:committed],size

def stamp(path):
    try:
        s=path.stat();return s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns
    except FileNotFoundError:return None

def stable_bytes(path):
    wal=Path(str(path)+'-wal')
    for _ in range(4):
        before=(stamp(path),stamp(wal))
        raw=path.read_bytes();w=wal.read_bytes() if before[1] else b''
        if before==(stamp(path),stamp(wal)):return raw,w
        time.sleep(.1)
    raise RuntimeError('source changed during snapshot; retry later')

def decrypt_page(page,pgno,key,mac):
    start=16 if pgno==1 else 0
    if len(page)!=PAGE:raise ValueError('partial database page')
    expected=hmac.new(mac,page[start:PAGE-64]+struct.pack('<I',pgno),hashlib.sha512).digest()
    if not hmac.compare_digest(expected,page[-64:]):raise ValueError('page HMAC failed: '+str(pgno))
    body=AES.new(key,AES.MODE_CBC,page[PAGE-80:PAGE-64]).decrypt(page[start:PAGE-80])
    return (b'SQLite format 3\0'+body if pgno==1 else body)+b'\0'*80

def snapshot(source,destination,key):
    raw,wal=stable_bytes(source)
    if len(raw)<PAGE or len(raw)%PAGE:raise ValueError('invalid database size')
    mac=hashlib.pbkdf2_hmac('sha512',key,bytes(v^0x3a for v in raw[:16]),2,32)
    frames,size=committed_frames(wal)
    # Only decrypt final committed page versions; stale/free pages may be uninitialised.
    final={n:p for n,p in frames};size=size or len(raw)//PAGE
    destination.parent.mkdir(parents=True,exist_ok=True)
    tmp=destination.with_suffix('.tmp')
    try:
        with tmp.open('wb') as out:
            for n in range(1,size+1):
                page=final.get(n,raw[(n-1)*PAGE:n*PAGE])
                if page==b'\0'*PAGE:out.write(page)
                else:out.write(decrypt_page(page,n,key,mac))
        check_deadline=time.monotonic()+20
        with closing(sqlite3.connect(tmp.resolve().as_uri()+"?immutable=1",uri=True)) as c:
            c.execute('pragma mmap_size=268435456')
            c.set_progress_handler(lambda: int(time.monotonic()>check_deadline),10000)
            result=c.execute('pragma quick_check').fetchall()
            if result!=[('ok',)]:raise ValueError('SQLite integrity check failed')
        os.replace(tmp,destination)
    finally:
        if tmp.exists():tmp.unlink()
    return {'pages':size,'walFrames':len(frames),'bytes':destination.stat().st_size}
