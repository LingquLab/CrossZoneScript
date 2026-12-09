import json,subprocess
from transport import find_ssh
CODE=r'''
import json,pathlib,re
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1')
r=json.loads((root/'test-receipt-attempt6.json').read_text());assert r['status']=='FAIL'
start=r['started'];out={'receipt':{k:v for k,v in r.items() if k in ['status','first_errors','started','elapsed_seconds','exit_code']},'host_store_ready':[],'sdk_errors':[]}
lines=(root/'test-attempt6.stdout.log').read_text(errors='replace').splitlines()
out['host_store_ready']=[x[:250] for x in lines if 'HOST_STORE' in x][:16]
for base in [root/'shmem-logs',pathlib.Path('/root/shmem/log')]:
 if not base.exists():continue
 for p in sorted(base.glob('*.log'),key=lambda p:p.stat().st_mtime,reverse=True):
  if not start-5<=p.stat().st_mtime<=start+r.get('elapsed_seconds',1200)+60:continue
  selected=[x[:650] for x in p.read_text(errors='replace').splitlines() if re.search(r'error|fail|invalid|timeout',x,re.I)]
  if selected:out['sdk_errors'].append({'file':str(p),'lines':selected[:12]})
  if len(out['sdk_errors'])>=3:break
 if len(out['sdk_errors'])>=3:break
out['stderr_tail']=(root/'test-attempt6.stderr.log').read_text(errors='replace')[-2200:]
print(json.dumps(out,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=CODE,text=True,capture_output=True,timeout=70)
assert p.returncode==0,p.stderr[-1200:]
print(p.stdout.strip())
