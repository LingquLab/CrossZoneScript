import pathlib,sqlite3,json
root=pathlib.Path.cwd().resolve()
assert root.name=='e261ef04-9bc3-44de-a6df-8f3a9f812bc9'
p=root/'bridge.sqlite3'
assert p.is_file()
with sqlite3.connect(p.as_uri()+'?mode=ro',uri=True,timeout=5) as c:
 rows=c.execute('SELECT rowid,id,length(text),created FROM outbox WHERE sent=0 ORDER BY rowid').fetchall()
 print(json.dumps({'inbound_exec_received':True,'session':root.name,'pending_count':len(rows),'pending_metadata':rows[:6],'texts_exported':False}))
