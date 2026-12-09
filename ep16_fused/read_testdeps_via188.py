"""Read saved terminal evidence only; do not repeat downloads or transfers."""
import json,pathlib
files=[]
for folder in [pathlib.Path.cwd(),*list(pathlib.Path.cwd().parents)[:9]]:
 run=folder/'runs/ep16-testdeps-via188/1/execution'
 if run.is_dir():
  files.append(run/'stdout.log');files.append(run/'stderr.log')
 if folder.name=='execution' and folder.parent.name=='1':
  files.extend([folder/'stdout.log',folder/'stderr.log'])
seen=set();out=[]
for p in files:
 if str(p) in seen or not p.is_file():continue
 seen.add(str(p))
 raw=p.read_text(encoding='utf-8',errors='replace')
 if p.name=='stdout.log':
  try:
   d=json.loads(raw)
   row={k:v for k,v in d.items() if k!='host84'}
   if 'host84' in d:
    diag=d['host84'];row['host84']={k:v for k,v in diag.items() if k!='startup_evidence'}
    ev=diag.get('startup_evidence',[]);row['host84']['startup_evidence']=ev[:10]
   out.append(row)
  except (ValueError,TypeError):out.append({'file':str(p),'parse_failed':True,'bytes':len(raw.encode())})
 else:out.append({'stderr_bytes':len(raw.encode()),'tail':raw[-1400:]})
assert out,'Saved terminal execution evidence not found'
s=json.dumps({'saved_results':out},separators=(',',':'));assert len(s.encode())<14000;print(s)
