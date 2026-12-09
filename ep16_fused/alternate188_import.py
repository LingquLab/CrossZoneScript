"""Check native loading with torch_npu libraries in the isolated runtime."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,shlex,subprocess
r=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host188-v2');p=r/'prepare-receipt.json';d=json.loads(p.read_text());assert d['status']=='PREPARATION_FAILED' and d.get('import_rc')==1
python=d['python']
q=subprocess.run([python,'-c','import importlib.util,json,pathlib; print(json.dumps([str(pathlib.Path(importlib.util.find_spec(x).origin).parent/"lib") for x in ("torch","torch_npu")]))'],capture_output=True,text=True,timeout=30)
assert q.returncode==0,q.stderr[-400:]
libs=json.loads(q.stdout);libs.append(d['sdk']+'/lib')
script='source '+shlex.quote(d['cann']+'/set_env.sh')+' >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\nexport LD_LIBRARY_PATH='+shlex.quote(':'.join(libs))+':${LD_LIBRARY_PATH:-}\n'+shlex.join([python,'-c','import torch, torch_npu, deep_ep, deep_ep._C; print("native_import_pass")'])
q=subprocess.run(['bash','--noprofile','--norc','-c',script],capture_output=True,text=True,timeout=90)
(r/'import2.stdout.log').write_text(q.stdout);(r/'import2.stderr.log').write_text(q.stderr)
d.update(import_rc=q.returncode,library_paths=libs)
if q.returncode==0:d.update(status='PREPARED');d.pop('error',None)
else:d['error']='Native loading failed: '+q.stderr[-900:]
p.write_text(json.dumps(d,indent=2));print(json.dumps(d,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=150)
if p.returncode:raise RuntimeError(p.stderr[-600:])
print(p.stdout.strip())
