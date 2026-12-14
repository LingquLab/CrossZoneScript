"""Check exact per-node MegaMoE deployment roots; no NPU workload."""
import argparse
import base64
import json
from pathlib import Path
import shlex
from pod_probe import run_jump

CONTAINER = r'''
import hashlib,importlib,json,os,pathlib,sys
rows=[]
for kind in ['ep64','pr19']:
 root=pathlib.Path('/workspace/final-reduce-6989-'+kind+'-node'+str(INDEX))
 row={'kind':kind,'root':str(root),'exists':root.is_dir()}
 if root.is_dir():
  for name in ['revision.txt','python.txt']:
   p=root/name
   if p.is_file() and p.stat().st_size<200:
    value=p.read_text(errors='replace').strip()
    import re
    if re.fullmatch(r'[A-Za-z0-9_./:+ -]+',value): row[name]=value
  source=root/'src'
  row['source_exists']=source.is_dir()
  test=source/'tests/test_mega_moe.py'
  row['test_exists']=test.is_file()
  if test.is_file(): row['test_sha256']=hashlib.sha256(test.read_bytes()).hexdigest()
  row['lib_exists']=(root/'lib').is_dir()
  if kind=='ep64' and source.is_dir():
   os.chdir(source);sys.path.insert(0,str(source))
   try:
    m=importlib.import_module('deep_gemm')
    row['source_import']={'ok':True,'file':m.__file__,'version':str(getattr(m,'__version__','unknown'))}
   except Exception as e: row['source_import']={'ok':False,'error_type':type(e).__name__}
 rows.append(row)
print('DEPLOY_MAP='+json.dumps({'node':INDEX,'python':sys.executable,'deployments':rows}))
'''

JUMP=r'''
import base64,json,shlex,subprocess
from concurrent.futures import ThreadPoolExecutor
def node(i):
 code='INDEX='+str(i)+'\n'+CONTAINER
 encoded=base64.b64encode(code.encode()).decode('ascii')
 launch='import base64;exec(base64.b64decode("'+encoded+'"))'
 shell='source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1; export PYTHONDONTWRITEBYTECODE=1; python3 -c '+shlex.quote(launch)
 command='docker exec deepep_test bash -lc '+shlex.quote(shell)
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+i),command],capture_output=True,text=True,timeout=55)
  row={'node':i,'rc':p.returncode}
  for line in p.stdout.splitlines():
   if line.startswith('DEPLOY_MAP='): row['evidence']=json.loads(line.split('=',1)[1])
  return row
 except Exception as e: return {'node':i,'error_type':type(e).__name__}
with ThreadPoolExecutor(max_workers=4) as pool: rows=list(pool.map(node,range(8)))
print(json.dumps({'nodes':rows},separators=(',',':')))
'''

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 code='CONTAINER='+repr(CONTAINER)+'\n'+JUMP
 encoded=base64.b64encode(code.encode()).decode('ascii')
 launch='import base64;exec(base64.b64decode("'+encoded+'"))'
 result=json.loads(run_jump(args,'python3 -c '+shlex.quote(launch),timeout=140))
 payload=json.dumps(result,separators=(',',':'));assert len(payload.encode())<16000
 print(payload)

if __name__=='__main__':main()
