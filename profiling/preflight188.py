"""One bounded read-only admission check on host188; no environment repair."""
import json
from pathlib import Path
import subprocess
from build_combine_host81 import find_ssh
REMOTE=r'''
import concurrent.futures,glob,json,os,re,shutil,subprocess
from pathlib import Path

def probe(i):
 h=subprocess.run(['npu-smi','info','-t','health','-i',str(i)],capture_output=True,text=True,timeout=10)
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=10)
 m=re.search(r'Health Status\s*:\s*(.*)',h.stdout,re.I)
 return [i,m.group(1).strip() if m and h.returncode==0 else 'UNKNOWN',p.returncode==0 and 'No process in device' in p.stdout]
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:cards=list(pool.map(probe,range(16)))
o={'host':'90.90.93.188','read_only':True,'device_launch':False,'health_ok':sum(x[1]=='OK' for x in cards),'idle':sum(x[2] for x in cards),'not_ready':[x for x in cards if x[1]!='OK' or not x[2]]}
cann=[]
for root in ['/usr/local/Ascend/cann-9.3.0','/usr/local/Ascend/ascend-toolkit/latest','/usr/local/Ascend/cann']+glob.glob('/usr/local/Ascend/*'):
 p=Path(root)
 if (p/'set_env.sh').is_file() and (p/'include/acl/acl.h').is_file():
  real=str(p.resolve())
  if real not in [x['root'] for x in cann]:cann.append({'root':real,'bisheng':(p/'bin/bisheng').is_file()})
o['cann']=cann[:3]
base='/root/deepep-build-validation'
sdk=glob.glob(base+'/frozen-A-sdk-host188-v1/shmem/deepep-sdk.json')+glob.glob(base+'/*/sdk/deepep-sdk.json')+glob.glob(base+'/*/shmem/deepep-sdk.json')
o['sdk']=list(dict.fromkeys(str(Path(p).parent) for p in sdk))[:4]
donors=glob.glob(base+'/*/source/third-party')
o['third_party']=[p for p in donors if all((Path(p)/name).is_dir() for name in ('deep_jit','fmt','catlass','shmem'))][:4]
py=glob.glob('/home/miniforge3/envs/*/bin/python')+glob.glob('/root/miniforge3/envs/*/bin/python')+glob.glob(base+'/*/runtime/bin/python')
py=sorted(set(py),key=lambda p:('tyf_py311' not in p,'py311' not in p,p))
if shutil.which('python3'):py.append(shutil.which('python3'))
o['python']=[]
for p in py[:6]:
 try:
  env=os.environ.copy();env['TORCH_DEVICE_BACKEND_AUTOLOAD']='0'
  cmd="import importlib.util,json,sys;print(json.dumps({'version':sys.version.split()[0],'torch':importlib.util.find_spec('torch') is not None,'torch_npu':importlib.util.find_spec('torch_npu') is not None}))"
  r=subprocess.run([p,'-c',cmd],capture_output=True,text=True,timeout=8,env=env)
  if r.returncode:continue
  d=json.loads(r.stdout);d['path']=p;o['python'].append(d)
  if d['torch'] and d['torch_npu']:break
 except (OSError,ValueError,subprocess.TimeoutExpired):pass
print(json.dumps(o,ensure_ascii=True,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=105)
Path('host188-preflight.stdout.log').write_text(p.stdout)
Path('host188-preflight.stderr.log').write_text(p.stderr)
assert p.returncode==0,'Host188 bounded preflight failed'
s=json.dumps(json.loads(p.stdout),ensure_ascii=True,separators=(',',':'))
assert len(s.encode())<3100
print(s)
