import json,logging
from concurrent.futures import ThreadPoolExecutor
from run_pod94_99 import parse_9499_hosts,ssh_exec
logging.disable(logging.CRITICAL)
u,entries=parse_9499_hosts()
code=r'''
import pathlib,shutil,subprocess,json
paths=set(filter(None,[shutil.which('python3'),shutil.which('python')]))
for pattern in ['/usr/local/python*/bin/python3','/mnt/share/*/bin/python','/mnt/share/*/*/bin/python','/mnt/share/*/*/*/bin/python','/mnt/share/*/*/*/bin/python3','/opt/*/bin/python','/root/*/envs/*/bin/python','/opt/conda/bin/python','/opt/conda/envs/*/bin/python','/root/miniconda3/bin/python','/root/miniconda3/envs/*/bin/python','/root/anaconda3/envs/*/bin/python','/usr/local/bin/python3','/usr/bin/python3']:
 import glob
 paths.update(glob.glob(pattern))
rows=[]
for path in sorted(paths):
 try:
  r=subprocess.run([path,'-c','import sys,importlib.util,json; print(json.dumps({"version":sys.version.split()[0],"torch":importlib.util.find_spec("torch") is not None,"torch_npu":importlib.util.find_spec("torch_npu") is not None}))'],capture_output=True,text=True,timeout=15)
  rows.append({'python':path,'rc':r.returncode,'info':json.loads(r.stdout) if r.returncode==0 else {}})
 except Exception as e: rows.append({'python':path,'error':type(e).__name__})
print(json.dumps({'interpreters':rows}))
'''
def one(item):
 h,pw=item
 rc,out,err=ssh_exec(h,u,pw,['python3','-c',code],timeout=90)
 return {'host':h,'rc':rc,'report':json.loads(out) if rc==0 else {}}
with ThreadPoolExecutor(max_workers=8) as pool: rows=list(pool.map(one,entries))
print(json.dumps({'hosts':rows}))
assert all(r['rc']==0 for r in rows)
