import pathlib,json
root=pathlib.Path.cwd().resolve()
assert root.name=='e261ef04-9bc3-44de-a6df-8f3a9f812bc9'
rows=[]
for p in root.rglob('*'):
 if not p.is_file() or 'bs256-container-precision' not in str(p.relative_to(root)): continue
 if p.name not in ('stderr.log','stdout.log','execution.json'): continue
 with p.open('rb') as f:
  f.seek(max(0,p.stat().st_size-5000)); text=f.read().decode('utf-8','replace')
 lines=[l[:300] for l in text.splitlines() if any(k in l.lower() for k in ('assert','error','failed','traceback','unavailable','busy','indeterminate','exit_code','status'))][-8:]
 rows.append({'file':str(p.relative_to(root)),'bytes':p.stat().st_size,'diagnostic':lines})
print(json.dumps({'saved_execution':rows[:8]}))
