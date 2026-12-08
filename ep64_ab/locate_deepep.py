import json,logging,shlex
from run_pod94_99 import parse_9499_hosts,ctr_exec,PYTHON_BIN
logging.disable(logging.CRITICAL)
u,entries=parse_9499_hosts();h,pw=entries[0]
code=r'''
import pathlib,json,glob,subprocess
paths=[]
patterns=['/opt/deepgemm-ep64/**/deep_ep/__init__.py','/usr/local/lib/python*/site-packages/deep_ep/__init__.py','/usr/local/python*/lib/python*/site-packages/deep_ep/__init__.py','/mnt/share/t00953803/*/deep_ep/__init__.py','/mnt/share/t00953803/*/*/deep_ep/__init__.py','/mnt/share/t00953803/*/*/*/deep_ep/__init__.py','/workspace/*/deep_ep/__init__.py','/home/*/DeepEP/deep_ep/__init__.py']
for pattern in patterns:
 for name in glob.glob(pattern,recursive='**' in pattern):
  p=pathlib.Path(name); repo=p.parent.parent
  paths.append({'package':str(p.parent),'extensions':[str(x) for pat in ('*.so','build/lib*/*.so','build/lib*/*/*.so') for x in repo.glob(pat)][:8],'repo':str(repo),'has_setup':(repo/'setup.py').exists()})
print(json.dumps({'existing_deepep':paths[:15],'opt_entries':[str(p) for p in pathlib.Path('/opt/deepgemm-ep64').glob('*')][:12]}))
'''
rc,out,err=ctr_exec(h,u,pw,shlex.join([PYTHON_BIN,'-c',code]),timeout=45)
assert rc==0
print(out.strip())
