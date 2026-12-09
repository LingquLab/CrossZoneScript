"""Compare failed and successful uninstrumented dispatch artifacts, read only."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import hashlib,json,pathlib
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
r={'read_only':True,'artifacts':[]}
for label,cache in [('failed',root/'fixed-compare-v4/candidate-jit-cache'),('passed',root/'fixed-clean512-v1/candidate-jit-cache')]:
 for p in cache.rglob('kernel.o'):
  if not p.parent.name.startswith('dispatch.'):continue
  row={'label':label,'cache_key':p.parent.name,'object_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'object_bytes':p.stat().st_size}
  for name in ('kernel.asc','meta.json'):
   f=p.with_name(name)
   if f.exists():row[name+'_sha256']=hashlib.sha256(f.read_bytes()).hexdigest()
  f=p.with_name('meta.json')
  if f.exists():
   m=json.loads(f.read_text());row['metadata_keys']=sorted(m)
   row['metadata_selected']={k:v for k,v in m.items() if any(x in k.lower() for x in ('version','compiler','flags','arch','hash','key','signature'))}
  r['artifacts'].append(row)
r['objects_identical']=len(r['artifacts'])==2 and r['artifacts'][0]['object_sha256']==r['artifacts'][1]['object_sha256']
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<16000;print(text)
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=60)
if p.returncode:raise RuntimeError(p.stderr[-500:])
print(p.stdout.strip())
