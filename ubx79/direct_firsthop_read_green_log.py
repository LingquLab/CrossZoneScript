import json
from pathlib import Path
base=Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
files=sorted(base.glob('direct-firsthop48-*.log'),key=lambda p:p.stat().st_mtime,reverse=True)
found=[]
for f in files:
 try:
  for line in f.read_text(errors='replace').splitlines():
   line=line.strip()
   if not line.startswith('{'):continue
   try:d=json.loads(line)
   except ValueError:continue
   if d.get('requested_case_passed') and d.get('cases'):
    found.append((f.stat().st_mtime,f,d))
 except OSError:pass
assert found,'No saved green direct-first-hop result log found'
_,f,d=max(found,key=lambda x:x[0])
assert d['cases'][0]['system']['bytes']==88551424
out=dict(read_only=True,green_log=str(f),result=d)
assert len(json.dumps(out).encode())<24000
print(json.dumps(out))
