import json,subprocess
from transport import find_ssh
code=r'''
import json,pathlib,os
r=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1');out={}
r=r/'store-init-diagnostic-v1'
for name in ['result.json','occupancy.json','stdout.log','stderr.log',*[p.name for p in sorted(r.glob('rank-*.jsonl'))]]:
 p=r/name
 if not p.exists():out[name]={'exists':False};continue
 if p.name=='result.json':
  d=json.loads(p.read_text());out[name]=d
  if d.get('launcher_pid'):
   try:os.kill(d['launcher_pid'],0);out['launcher_alive']=True
   except ProcessLookupError:out['launcher_alive']=False
 else:out[name]={'bytes':p.stat().st_size,'tail':p.read_text(errors='replace')[-1800:]}
print(json.dumps(out,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=code,text=True,capture_output=True,timeout=45)
assert p.returncode==0,p.stderr[-900:]
print(p.stdout.strip())
