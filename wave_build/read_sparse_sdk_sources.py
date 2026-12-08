"""Find pinned complete SDK source for private sparse-QP builds; no mutation."""
import concurrent.futures
import json
import runpy
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
find_ssh = runpy.run_path(str(HERE.parent / 'step1/transport.py'))['find_ssh']
CODE = r'''
from pathlib import Path
import json, subprocess
rows=[]
for rel in DONORS:
 p=Path('/root/deepep-build-validation')/rel/'source/third-party/shmem'
 row=dict(path=str(p),complete=(p/'scripts/build.sh').is_file(),git=(p/'.git').exists())
 if row['git']:
  q=subprocess.run(['git','-C',str(p),'rev-parse','HEAD'],capture_output=True,text=True,timeout=10)
  row['revision']=q.stdout.strip() if q.returncode==0 else None
  q=subprocess.run(['git','-C',str(p),'status','--porcelain','--untracked-files=no'],capture_output=True,text=True,timeout=10)
  row['tracked_clean']=q.returncode==0 and not q.stdout.strip()
 row['json_cached']=(p/'3rdparty/json/single_include/nlohmann/json.hpp').is_file()
 rows.append(row)
print(json.dumps(dict(read_only=True,device_launch=False,sources=rows),separators=(',',':')))
'''
DONORS = {
 '90.90.93.81': ['baseline807-host81-6473-v1', 'ubx-ep16-group4-short-queue-5018b80-host81-v1'],
 '90.90.93.79': ['ep16-2x8p-c93976d418b9-host79-v1', 'ep16-2x8p-b1d6ceb198de-host79-v1'],
 '90.90.93.188': ['ep16-2x8p-5abd8cb157e1-host188-cann93-v1', 'pr85-put1-1cf505d-host188-v2'],
}

def read(item):
 host, donors = item
 q=subprocess.run([*find_ssh(host), 'python3 -'],input='DONORS='+repr(donors)+'\n'+CODE,capture_output=True,text=True,timeout=90)
 assert q.returncode==0, 'Pinned source inventory failed; inspect saved query output'
 return dict(host=host, **json.loads(q.stdout))

with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
 rows=list(pool.map(read,DONORS.items()))
print(json.dumps(dict(read_only=True,device_launch=False,environments=rows),separators=(',',':')))
