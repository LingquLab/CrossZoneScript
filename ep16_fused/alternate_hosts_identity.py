"""Resolve current NPU workloads and Python/SDK compatibility, no NPU launch."""
import concurrent.futures,json,subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,re,subprocess
r={'read_only':True,'processes':[]}
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=15)
for pid in re.findall(r'Process id\s*:\s*(\d+)',p.stdout):
 for _ in range(4):
  d=pathlib.Path('/proc')/pid
  try:
   fields=(d/'stat').read_text().split(') ',1)[1].split();args=(d/'cmdline').read_bytes().split(b'\0');scripts=[pathlib.Path(x.decode(errors='replace')).name for x in args if x.endswith(b'.py')]
   r['processes'].append({'pid':int(pid),'ppid':int(fields[1]),'comm':(d/'comm').read_text().strip(),'cwd':str((d/'cwd').resolve()),'scripts':scripts});pid=fields[1]
  except OSError:break
  if int(pid)<=1:break
base=pathlib.Path('/root/deepep-build-validation');r['sdk_identity']=[]
for f in list(base.glob('*/sdk/deepep-sdk.json'))+list(base.glob('*/shmem/deepep-sdk.json')):
 try:j=json.loads(f.read_text())
 except (ValueError,OSError):continue
 r['sdk_identity'].append({'file':str(f),'revision':j.get('revision'),'build':j.get('build')})
 if len(r['sdk_identity'])==8:break
r['python_paths']=[str(p) for p in pathlib.Path('/root/miniforge3/envs').glob('*/bin/python')][:12]
print(json.dumps(r,separators=(',',':')))
'''
def run(h):
 p=subprocess.run([*find_ssh(h),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=75)
 return {'host':h,'rc':p.returncode,'result':json.loads(p.stdout) if p.returncode==0 else p.stderr[-400:]}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:print(json.dumps(list(pool.map(run,['90.90.93.188','90.90.93.79'])),separators=(',',':')))
