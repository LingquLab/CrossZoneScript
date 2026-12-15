"""Check existing memory filesystems and cached artifacts on the two low-disk C hosts."""
import json
import retry_20261215 as retry
from prepare import WORK,jump

PROBE=r'''import json,os,pathlib
def fs(path):
 info=os.statvfs(path);mounts=[]
 for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines():
  left,right=line.split(' - ',1);fields=left.split()
  if path==fields[4]:mounts.append(right.split()[0])
 return dict(path=path,available_bytes=info.f_bavail*info.f_frsize,device=os.stat(path).st_dev,mount_types=mounts)
task=pathlib.Path('/home/hzy/test-runs/pr43-m128-smallbs64-20261214/m128')
p=task/'jit/prepared.json';ready=json.loads(p.read_text()) if p.is_file() else None
print(json.dumps(dict(filesystems=[fs(p) for p in ['/','/run','/dev/shm']],cached_artifacts_exist=ready is not None,cache_entries=len(ready['entries']) if ready else 0,world=ready.get('world') if ready else None,batch_sizes=ready.get('batch_sizes') if ready else None)))
'''

if __name__=='__main__':
 host='''import json,subprocess
p=subprocess.run(['python3','-B','-'],input=PROBE_VALUE,capture_output=True,text=True,timeout=10);assert p.returncode==0,p.stderr[-800:]
out=dict(host=json.loads(p.stdout))
p=subprocess.run(['docker','exec','-i','deepep_test','python3','-B','-'],input=PROBE_VALUE,capture_output=True,text=True,timeout=10);assert p.returncode==0,p.stderr[-800:]
out['container']=json.loads(p.stdout);print(json.dumps(out))
'''.replace('PROBE_VALUE',repr(PROBE))
 code='''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,subprocess
def one(host):
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=HOST_CODE,capture_output=True,text=True,timeout=35)
 assert p.returncode==0,p.stderr[-900:]
 return dict(endpoint=host,**json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,['7.248.102.58','7.248.102.64']))
print(json.dumps(dict(read_only=True,npu_initialized=False,occupancy_checked=False,files_deleted=0,observed_at_utc=datetime.now(timezone.utc).isoformat(),nodes=nodes)))
'''.replace('HOST_CODE',repr(host))
 result=jump(code,50)
 (WORK/'global-memory-capacity.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result))
