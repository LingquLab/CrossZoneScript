import argparse,json,pathlib,sqlite3
from recover_outbox import recover
p=argparse.ArgumentParser(); p.add_argument('--args-file',required=True,type=pathlib.Path)
a=json.loads(p.parse_args().args_file.read_text())
root=pathlib.Path.cwd().resolve()
assert root.name==a['session']
db=root/'bridge.sqlite3'
assert db.is_file()
with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=5) as c:
 pending=c.execute('SELECT count(*) FROM outbox WHERE sent=0').fetchone()[0]
if pending:
 print(json.dumps(recover(root,a['recovery_id'],a['session']),separators=(',',':')))
else:
 print(json.dumps({'recovery':'NO_PENDING_MESSAGES','removed':0,'tests_started':False}))
