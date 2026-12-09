"""Back up and compact only the queued .84 prerequisite result blocking delivery.

Keep its event identity, task status and execution facts; preserve original text locally.
"""
import argparse,json,sqlite3
from pathlib import Path

SESSION='85a94db2-3a94-40ae-9a34-715a35632a19'

def repair(root):
 assert root.name==SESSION and (root/'bridge.sqlite3').is_file()
 db=sqlite3.connect(root/'bridge.sqlite3',timeout=15);db.row_factory=sqlite3.Row
 try:
  db.execute('BEGIN IMMEDIATE')
  row=db.execute('SELECT id,text FROM outbox WHERE sent=0 ORDER BY rowid LIMIT 1').fetchone()
  if row is None:db.commit();return {'pending':0,'compacted':False}
  text=row['text'];body=text.removeprefix('CROSS_ZONE\n').strip()
  if body.startswith('```json\n') and body.endswith('\n```'):body=body[8:-4]
  event=json.loads(body)
  report={'head_task':event.get('task_id'),'iteration':event.get('iteration'),
   'kind':event.get('type'),'bytes':len(text.encode()),'compacted':False}
  if (event.get('task_id'),event.get('iteration'),event.get('type'))!=('ep16-urma-bs512-84-prerequisites',2,'RESULT'):
   db.commit();return report
  directory=root/'transport-recovery';directory.mkdir(exist_ok=True)
  backup=directory/(row['id']+'.original.txt')
  if backup.exists():assert backup.read_text(encoding='utf-8')==text
  else:
   with backup.open('x',encoding='utf-8',newline='') as stream:stream.write(text)
  event['summary']='Full prerequisite evidence retained locally; oversized delivery summary compacted after repeated HTTP 403. No server command was repeated.'
  updated='```json\n'+json.dumps(event,ensure_ascii=False,sort_keys=True,separators=(',',':'))+'\n```'
  assert len(updated.encode())<1000
  changed=db.execute('UPDATE outbox SET text=? WHERE id=? AND text=? AND sent=0',(updated,row['id'],text)).rowcount
  assert changed==1
  db.commit();report.update(compacted=True,new_bytes=len(updated.encode()),backup=backup.name)
  return report
 except Exception:
  db.rollback();raise
 finally:db.close()

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file');p.parse_args()
 print(json.dumps(repair(Path.cwd()),separators=(',',':')))

if __name__=='__main__':main()
