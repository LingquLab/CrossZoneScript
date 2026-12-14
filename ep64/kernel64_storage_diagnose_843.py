"""Inspect only task-owned disk use and candidate writable filesystems."""
import concurrent.futures
import json
import smoke64_843 as driver

CHECK = r'''
import json,os,time
from pathlib import Path
r=Path(REMOTE); run=r/'kernel64-01'
filesystems=[]
for name in ('/home','/workspace','/assets','/runtime','/share','/tmp','/var/tmp','/dev/shm'):
 p=Path(name)
 if not p.is_dir():continue
 s=os.statvfs(p)
 filesystems.append(dict(path=name,free_bytes=s.f_bavail*s.f_frsize,
   total_bytes=s.f_blocks*s.f_frsize,read_only=bool(s.f_flag & os.ST_RDONLY),
   writable_access=os.access(p,os.W_OK),device=p.stat().st_dev))
sizes=[]; deadline=time.monotonic()+12; visited=0
for child in sorted(r.iterdir()):
 if time.monotonic()>deadline:break
 total=0; count=0
 if child.is_file():total=child.stat().st_size;count=1
 elif child.is_dir() and not child.is_symlink():
  for current,dirs,files in os.walk(child,followlinks=False):
   for name in files:
    try:total+=(Path(current)/name).lstat().st_size;count+=1
    except OSError:pass
   visited+=len(files)
   if visited>100000 or time.monotonic()>deadline:break
 sizes.append(dict(name=child.name,bytes=total,files=count))
print(json.dumps(dict(filesystems=filesystems,task_children=sizes,
 run_exists=run.exists(),started=(run/'started.json').exists(),
 node_result=(run/'node-result.json').read_text() if (run/'node-result.json').exists() else None)))
'''

if __name__ == '__main__':
    root = driver.ROOT / 'kernel64-01-control'
    assert root.is_dir() and not (root / 'launched.json').exists()
    driver.ROOT = root
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(lambda alias: dict(alias=alias, **driver.remote(
            alias, driver.bind(CHECK), alias+'-storage-diagnose', 45)), ['ep64-58','ep64-64']))
    print(json.dumps(dict(read_only=True,hosts=hosts,npu_workload_started=False)))
