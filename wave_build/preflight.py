"""Bounded read-only compile prerequisites on the three user-selected hosts."""
import concurrent.futures
import json
from pathlib import Path
import runpy
import subprocess

HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
REMOTE=r'''
import glob,json,subprocess
from pathlib import Path
base=Path('/root/deepep-build-validation')
configs=[]
for p in sorted(base.glob('*/config.json')):
 try:d=json.loads(p.read_text())
 except (ValueError,OSError):continue
 configs.append({k:d[k] for k in ('cann','sdk','python','third_party') if k in d})
canns=[]
for c in ['/usr/local/Ascend/cann-9.3.0','/usr/local/Ascend/cann-9.2.T101','/usr/local/Ascend/ascend-toolkit/latest']:
 p=Path(c)
 if (p/'bin/bisheng').is_file() and (p/'set_env.sh').is_file():canns.append(c)
sdks=[]
paths=[Path(d['sdk']) for d in configs if d.get('sdk')]
paths+=list(base.glob('*/sdk'))+list(base.glob('*/shmem'))
for p in dict.fromkeys(paths):
 if (p/'lib/libshmem.so').is_file() and (p/'include').is_dir():
  sdks.append(str(p))
 if len(sdks)>=5:break
py=[]
paths=[d['python'] for d in configs if d.get('python')]
for prefix in ['/home/miniforge3','/root/miniforge3','/root/anaconda3','/root/miniconda3']:
 paths+=glob.glob(prefix+'/envs/*/bin/python')
for p in dict.fromkeys(paths):
 if not Path(p).is_file():continue
 code='import importlib.util,json; print(json.dumps({n:bool(importlib.util.find_spec(n)) for n in ["torch","torch_npu","pip","pybind11"]}))'
 try:
  q=subprocess.run([p,'-c',code],capture_output=True,text=True,timeout=20)
  deps=json.loads(q.stdout)
  if deps.get('torch') and deps.get('torch_npu'):py.append(dict(path=p,deps=deps))
 except (OSError,ValueError,subprocess.TimeoutExpired):continue
 if len(py)>=3:break
donors=[]
for p in [Path(d['third_party']) for d in configs if d.get('third_party')]+list(base.glob('*/source/third-party')):
 if (p/'deep_jit/include').is_dir() and str(p) not in donors:donors.append(str(p))
 if len(donors)>=3:break
print(json.dumps(dict(read_only=True,device_launch=False,cann=canns,sdk=sdks,python=py,third_party=donors),separators=(',',':')))
'''
def inspect(host):
 try:
  q=subprocess.run([*find_ssh(host),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=250)
  Path('wave-compile-'+host.rsplit('.',1)[1]+'.stdout.log').write_text(q.stdout)
  Path('wave-compile-'+host.rsplit('.',1)[1]+'.stderr.log').write_text(q.stderr)
  assert q.returncode==0
  return dict(host=host,status='QUERY_PASS',**json.loads(q.stdout))
 except Exception as exc:return dict(host=host,status='QUERY_FAILED',error_type=type(exc).__name__)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
 rows=list(pool.map(inspect,['90.90.93.81','90.90.93.79','90.90.93.188']))
report=dict(read_only=True,device_launch=False,environments=rows)
Path('wave-compile-preflight.json').write_text(json.dumps(report,indent=2))
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<12000
print(text)
assert all(r['status']=='QUERY_PASS' for r in rows),'Read-only compile inventory failed; inspect saved status without replay'
