import json, sqlite3
from pathlib import Path

def find_db():
    candidates=[Path.cwd(),*Path.cwd().parents]
    for base in candidates:
        db=base/'bridge.sqlite3'
        if db.is_file(): return base,db
    for db in Path.cwd().glob('**/bridge.sqlite3'):
        if db.is_file(): return db.parent,db
    raise FileNotFoundError('bridge.sqlite3 not found')
root,db_path=find_db()
db=sqlite3.connect(db_path,timeout=15); db.row_factory=sqlite3.Row
try:
 rows=db.execute('SELECT id,text,sent FROM outbox WHERE sent=0 ORDER BY rowid LIMIT 20').fetchall()
 out=[]
 for row in rows:
  text=row['text']; body=text.removeprefix('CROSS_ZONE\n').strip()
  if body.startswith('```json\n') and body.endswith('\n```'): body=body[8:-4]
  try:
   event=json.loads(body)
   out.append({'id':row['id'],'bytes':len(text.encode()),'type':event.get('type'),'task_id':event.get('task_id'),'iteration':event.get('iteration'),'event_id':event.get('event_id'),'status':event.get('status')})
  except Exception as exc:
   out.append({'id':row['id'],'bytes':len(text.encode()),'parse_error':type(exc).__name__})
 print(json.dumps({'root':str(root),'db':str(db_path),'pending':db.execute('SELECT COUNT(*) FROM outbox WHERE sent=0').fetchone()[0],'rows':out},separators=(',',':')))
finally: db.close()
