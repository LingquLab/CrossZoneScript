import pathlib,json,re
root=pathlib.Path.cwd().resolve()
assert root.name=='e261ef04-9bc3-44de-a6df-8f3a9f812bc9'
a=list((root/'outbox-recovery').glob('queue-403-20261208-1-pending-*.json'))
assert len(a)==1
backup=json.loads(a[0].read_text(encoding='utf-8'))
rows=[]
for row in backup['rows']:
 text=row['text']; start=text.find('{'); end=text.rfind('}')
 try: obj=json.loads(text[start:end+1])
 except Exception:
  rows.append({'parseable':False}); continue
 result={k:obj.get(k) for k in ('task_id','iteration','type','status','execution','reason','detail') if k in obj}
 summary=obj.get('summary','')
 # Export only bounded saved result text; no raw backup envelope or source.
 result['summary_excerpt']=summary[:2600]
 rows.append(result)
print(json.dumps({'recovered_events':rows}))
