"""Read-only startup failure details for the private host84 RDMA probe."""
import json
import subprocess

from transport import find_ssh


REMOTE = r'''
import json,pathlib
d=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host84-v1/candidate-bs128-m512-rdmaraw-fix-v1')
r={'read_only':True,'directory_exists':d.exists()}
for name in ['diagnostic-receipt.json','command.json']:
 p=d/name
 if p.is_file():
  data=json.loads(p.read_text())
  if name=='diagnostic-receipt.json':r['receipt']={k:data.get(k) for k in ['status','error','started','pid','exit_code','header_sha256','raw_probe']}
  else:r['command']={'argv':data.get('argv'),'exports':{k:v for k,v in data.get('exports',{}).items() if k in ['MASTER_ADDR','MASTER_PORT','DEEPEP_SHMEM_ENDPOINT','ASCEND_HOME_PATH','SHMEM_ROOT','EP_JIT_CACHE_DIR']}}
for name in ['stderr.log','stdout.log']:
 p=d/name
 if p.is_file():r[name]={'bytes':p.stat().st_size,'tail':p.read_text(errors='replace')[-3500:]}
print(json.dumps(r,separators=(',',':')))
'''


p = subprocess.run([*find_ssh('90.90.93.84'), 'python3 -'], input=REMOTE,
                   text=True, capture_output=True, timeout=90)
if p.returncode:
    raise RuntimeError('read-only status failed: ' + p.stderr[-400:])
print(p.stdout.strip())
