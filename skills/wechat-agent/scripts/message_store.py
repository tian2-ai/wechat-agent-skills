from contextlib import closing
import base64,hashlib,json,sqlite3

def decode_body(v):
 if v is None:return ''
 if isinstance(v,str):return v
 v=bytes(v)
 if v.startswith(b'\x28\xb5\x2f\xfd'):
  import zstandard
  v=zstandard.ZstdDecompressor().decompressobj().decompress(v)
 return v.decode('utf-8',errors='replace')

SCHEMA='''
CREATE TABLE IF NOT EXISTS messages(k TEXT PRIMARY KEY, account TEXT, chat TEXT, server_id TEXT, ts INTEGER, sender TEXT, is_send INTEGER, local_type INTEGER, content TEXT, raw_hash TEXT);
CREATE INDEX IF NOT EXISTS messages_day ON messages(ts,chat);
CREATE TABLE IF NOT EXISTS observations(source TEXT, db TEXT, tab TEXT, local_id TEXT, k TEXT, PRIMARY KEY(source,db,tab,local_id));
CREATE TABLE IF NOT EXISTS revisions(k TEXT, hash TEXT, raw_json TEXT, PRIMARY KEY(k,hash));
CREATE TABLE IF NOT EXISTS files(source TEXT,path TEXT,sha256 TEXT,size INTEGER,mtime_ns INTEGER,PRIMARY KEY(source,path,sha256));
CREATE TABLE IF NOT EXISTS runs(source TEXT PRIMARY KEY,checked_at REAL,rows_seen INTEGER,files_seen INTEGER);
'''

def json_value(v):
 return {'base64':base64.b64encode(v).decode()} if isinstance(v,bytes) else v

def ingest(c,root,account,source):
 count=0
 for p in sorted((root/'message').glob('message_[0-9]*.db')):
  with closing(sqlite3.connect(p.resolve().as_uri()+"?immutable=1",uri=True)) as s:
   s.execute('pragma mmap_size=268435456');s.row_factory=sqlite3.Row
   ids={r[0]:r[1] for r in s.execute('select rowid,user_name from Name2Id')}
   own=[u for u in ids.values() if u and (account==u or account.startswith(u+'_'))]
   if not own:raise RuntimeError('account unresolved')
   me=max(own,key=len);lookup={hashlib.md5(u.encode()).hexdigest():u for u in ids.values() if u}
   for tab, in s.execute("select name from sqlite_master where type='table' and name glob 'Msg_*'"):
    if len(tab)!=36 or any(x not in '0123456789abcdef' for x in tab[4:]):raise RuntimeError('unexpected table')
    chat=lookup.get(tab[4:])
    if not chat:
     if s.execute('select 1 from ['+tab+'] limit 1').fetchone():raise RuntimeError('unresolved chat')
     continue
    for r in s.execute('select * from ['+tab+']'):
     sid=str(r['server_id'] or 0)
     identity=[me,chat,'server',sid] if sid!='0' else [me,chat,source,p.name,tab,str(r['local_id'])]
     k=hashlib.sha256(json.dumps(identity).encode()).hexdigest()
     raw=json.dumps({x:json_value(r[x]) for x in r.keys()},ensure_ascii=False,sort_keys=True)
     h=hashlib.sha256(raw.encode()).hexdigest();sender=ids.get(r['real_sender_id'],str(r['real_sender_id']))
     body=decode_body(r['message_content'])
     c.execute('insert or ignore into revisions values(?,?,?)',(k,h,raw))
     c.execute('insert into messages values(?,?,?,?,?,?,?,?,?,?) on conflict(k) do update set content=excluded.content,raw_hash=excluded.raw_hash', (k,me,chat,sid,r['create_time'],sender,int(sender==me),r['local_type'],body,h))
     c.execute('insert into observations values(?,?,?,?,?) on conflict(source,db,tab,local_id) do update set k=excluded.k',(source,p.name,tab,str(r['local_id']),k));count+=1
 return count
