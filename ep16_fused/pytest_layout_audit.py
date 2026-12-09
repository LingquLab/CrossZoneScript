"""Read actual module layouts on donor and private target, no mutation."""
import json,subprocess
from transport import find_ssh
out=[]
for h,code in [('90.90.93.184',"import importlib.util,json,pathlib; print(json.dumps({n:({'origin':s.origin,'directory':str(pathlib.Path(s.origin).parent),'is_file':pathlib.Path(s.origin).is_file()} if (s:=importlib.util.find_spec(n)) else None) for n in ('pytest','_pytest','pluggy','iniconfig','packaging')}))"),('90.90.93.188',"import pathlib,json; p=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host188-v2/runtime/lib/python3.11/site-packages'); print(json.dumps({'site':str(p.resolve()),'modules':[{'name':x.name,'symlink':x.is_symlink(),'init':(x/'__init__.py').is_file()} for x in p.iterdir() if any(n in x.name for n in ('pytest','pluggy','iniconfig','packaging'))]}))")]:
 import shlex
 py='/root/miniforge3/envs/py311_luya/bin/python' if h.endswith('184') else 'python3'
 p=subprocess.run([*find_ssh(h),py+' -c '+shlex.quote(code)],capture_output=True,text=True,timeout=60)
 out.append({'host':h,'rc':p.returncode,'result':json.loads(p.stdout) if p.returncode==0 else p.stderr[-400:]})
print(json.dumps(out,separators=(',',':')))
