import os, sqlite3, json, secrets, hashlib, hmac, base64, datetime, html, mimetypes
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse
from decimal import Decimal
ROOT=Path(__file__).parent; DATA=Path(os.getenv('DATA_DIR',ROOT/'data')); DATA.mkdir(exist_ok=True,parents=True)
USERS=['BADER','HAMOOD']; passwords={u:os.getenv(u+'_PASSWORD','') for u in USERS}; sessions={}
if __name__=='__main__' and any(len(p)<12 for p in passwords.values()): raise SystemExit('Set BADER_PASSWORD and HAMOOD_PASSWORD (at least 12 characters).')
def db():
 c=sqlite3.connect(DATA/'project.sqlite',timeout=20); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); return c
with db() as c:
 c.executescript('''CREATE TABLE IF NOT EXISTS stages(id INTEGER PRIMARY KEY, category TEXT, title TEXT, amount INTEGER, status TEXT DEFAULT 'Pending'); CREATE TABLE IF NOT EXISTS records(id INTEGER PRIMARY KEY, kind TEXT, amount INTEGER, payer TEXT, description TEXT, day TEXT, stage INTEGER REFERENCES stages(id), author TEXT, created TEXT, deleted INTEGER DEFAULT 0); CREATE TABLE IF NOT EXISTS attachments(id INTEGER PRIMARY KEY, record INTEGER REFERENCES records(id), name TEXT, mime TEXT, content BLOB); CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor TEXT, action TEXT, stamp TEXT);''')
 if not c.execute('SELECT 1 FROM stages').fetchone(): c.executemany('INSERT INTO stages(category,title,amount) VALUES(?,?,?)',[(a,b,int(v*1000)) for a,b,v in json.loads((ROOT/'schedule.json').read_text())])
 # Contract amendment: update existing stage without replacing IDs or records.
 changed=c.execute("UPDATE stages SET amount=? WHERE category=? AND title=? AND amount=?",(2000000,'Building','Completion of all works',200000)).rowcount
 if changed: c.execute('INSERT INTO audit(actor,action,stamp) VALUES(?,?,?)',('SYSTEM','Contract amendment: completion of all works increased by OMR 1800',datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=4))).isoformat(timespec='seconds')))
def now(): return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=4))).isoformat(timespec='seconds')
def audit(c,u,a): c.execute('INSERT INTO audit(actor,action,stamp) VALUES(?,?,?)',(u,a,now()))
class Handler(BaseHTTPRequestHandler):
 def reply(self,status,body,typ='application/json',headers={}):
  if not isinstance(body,bytes): body=json.dumps(body).encode() if typ=='application/json' else body.encode()
  self.send_response(status); self.send_header('Content-Type',typ); self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('X-Frame-Options','DENY'); self.send_header('Referrer-Policy','no-referrer')
  for k,v in headers.items(): self.send_header(k,v)
  self.end_headers(); self.wfile.write(body)
 def token(self): return next((x.strip()[4:] for x in self.headers.get('Cookie','').split(';') if x.strip().startswith('sid=')), '')
 def user(self):
  s=sessions.get(self.token()); return s[0] if s and s[1]>datetime.datetime.now().timestamp() else None
 def do_GET(self):
  p=urlparse(self.path).path; u=self.user()
  if p=='/': return self.reply(200,(ROOT/'index.html').read_bytes(),'text/html; charset=utf-8')
  if not u: return self.reply(401,{'error':'Sign in required'})
  with db() as c:
   if p=='/api/data':
    return self.reply(200,{'user':u,'csrf':self.token(),'stages':[dict(r) for r in c.execute('SELECT * FROM stages')],'records':[dict(r) for r in c.execute('SELECT * FROM records WHERE deleted=0 ORDER BY id DESC')],'attachments':[dict(r) for r in c.execute('SELECT a.id,a.record,a.name FROM attachments a JOIN records r ON r.id=a.record WHERE r.deleted=0')],'audit':[dict(r) for r in c.execute('SELECT * FROM audit ORDER BY id DESC LIMIT 500')]})
   if p.startswith('/file/'):
    r=c.execute('SELECT a.* FROM attachments a JOIN records r ON r.id=a.record WHERE a.id=? AND r.deleted=0',(p.split('/')[-1],)).fetchone()
    if r: return self.reply(200,r['content'],'application/octet-stream',{'Content-Disposition':'attachment; filename="'+''.join(x for x in r['name'] if x.isascii() and (x.isalnum() or x in '._-'))+'"'})
  self.reply(404,{'error':'Not found'})
 def do_POST(self):
  try:
   n=int(self.headers.get('Content-Length','0')); assert 0<n<=40_000_000,'Request too large'; d=json.loads(self.rfile.read(n)); p=self.path
   if p=='/api/login':
    u=d.get('user',''); pw=d.get('password',''); assert u in USERS and passwords[u] and hmac.compare_digest(pw,passwords[u]),'Invalid login'; t=secrets.token_urlsafe(32); sessions[t]=(u,datetime.datetime.now().timestamp()+43200); return self.reply(200,{'ok':True},headers={'Set-Cookie':'sid='+t+'; HttpOnly; SameSite=Strict; Path=/'+('; Secure' if os.getenv('HTTPS_ONLY')=='1' else '')})
   u=self.user(); assert u and hmac.compare_digest(self.headers.get('X-CSRF',''),self.token()),'Sign in again'
   with db() as c:
    if p=='/api/logout': sessions.pop(self.token(),None)
    elif p=='/api/stage':
     assert d['status'] in ['Pending','In progress','Completed']; c.execute('UPDATE stages SET status=? WHERE id=?',(d['status'],d['id'])); audit(c,u,'Updated stage '+str(d['id'])+' to '+d['status'])
    elif p=='/api/delete':
     c.execute('UPDATE records SET deleted=1 WHERE id=?',(d['id'],)); audit(c,u,'Deleted record '+str(d['id']))
    elif p=='/api/save':
     kind=d['kind']; assert kind in ['Expense','Contract payment','Variation','Site photo','Consultant note','Document','Timeline','Warranty']; desc=d['description'].strip(); assert desc and len(desc)<=4000,'Enter description'; payer=d.get('payer',''); amount=Decimal(str(d.get('amount') or 0))*1000; assert amount.is_finite() and amount==int(amount) and 0<=amount<=1000000000,'Invalid amount'; amount=int(amount); stage=d.get('stage') or None; day=datetime.date.fromisoformat(d.get('day') or now()[:10]).isoformat(); rid=d.get('id')
     if kind in ['Expense','Contract payment']: assert payer in USERS and amount>0,'Enter amount and payer'
     if kind=='Contract payment':
      s=c.execute('SELECT amount FROM stages WHERE id=?',(stage,)).fetchone(); assert s,'Select payment stage'; paid=c.execute('SELECT COALESCE(SUM(amount),0) FROM records WHERE stage=? AND kind="Contract payment" AND deleted=0 AND id!=?',(stage,rid or 0)).fetchone()[0]; assert paid+amount<=s[0],'Amount exceeds stage balance'
     else: stage=None
     vals=(kind,amount,payer,desc,day,stage)
     if rid: assert c.execute('SELECT 1 FROM records WHERE id=? AND deleted=0',(rid,)).fetchone(); c.execute('UPDATE records SET kind=?,amount=?,payer=?,description=?,day=?,stage=? WHERE id=?',vals+(rid,))
     else: rid=c.execute('INSERT INTO records(kind,amount,payer,description,day,stage,author,created) VALUES(?,?,?,?,?,?,?,?)',vals+(u,now())).lastrowid
     for f in d.get('files',[]):
      b=base64.b64decode(f['data'],validate=True); assert len(b)<=10_000_000,'File exceeds 10 MB'; assert f['name'].lower().endswith(('.pdf','.jpg','.jpeg','.png','.webp','.heic')),'Unsupported file'; c.execute('INSERT INTO attachments(record,name,mime,content) VALUES(?,?,?,?)',(rid,f['name'][:200],f.get('mime',''),b))
     audit(c,u,'Saved record '+str(rid)+' ('+kind+')')
    else: return self.reply(404,{'error':'Not found'})
   self.reply(200,{'ok':True})
  except Exception as e: self.reply(400,{'error':str(e) if isinstance(e,(AssertionError,ValueError)) else 'Unable to save request'})
if __name__=='__main__': ThreadingHTTPServer(('0.0.0.0',int(os.getenv('PORT','8080'))),Handler).serve_forever()
