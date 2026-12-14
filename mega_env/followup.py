"""Resolve remaining deployment and dependency questions without NPU allocation."""
import argparse
import base64
import json
from pathlib import Path
import shlex
from pod_probe import run_jump

CONTAINER = r'''
import hashlib, importlib, json, os, pathlib, subprocess, sys
r={'python':sys.executable,'python_version':sys.version.split()[0]}
for name in ['torch','torch_npu','deep_gemm']:
 try:
  m=importlib.import_module(name)
  r[name]={'import':True,'version':str(getattr(m,'__version__','unknown')),'file':getattr(m,'__file__',None)}
 except Exception as e: r[name]={'import':False,'error_type':type(e).__name__}
r['uburma']=pathlib.Path('/dev/uburma').exists()
r['worker_env']=pathlib.Path('/opt/deepgemm-ep64/etc/worker-env.sh').is_file()
r['paths']={}
for path in ['/workspace/final-reduce-6989','/workspace/final-reduce-6989/src','/workspace/zzy/DeepGEMM-Ascend-public','/opt/deepgemm-ep64']:
 p=pathlib.Path(path)
 item={'exists':p.exists(),'directory':p.is_dir(),'git_metadata':(p/'.git').exists()}
 if p.is_dir():
  item['entries']=[x.name for x in sorted(p.iterdir())][:16]
  test=p/'tests/test_mega_moe.py'
  if test.is_file(): item['test_sha256']=hashlib.sha256(test.read_bytes()).hexdigest()
  for name in ['python.txt','revision.txt','commit.txt']:
   f=p/name
   if f.is_file() and f.stat().st_size<500:
    value=f.read_text(errors='replace').strip()
    import re
    if re.fullmatch(r'[A-Za-z0-9_./:+ -]+',value): item[name]=value
  env=dict(os.environ,GIT_OPTIONAL_LOCKS='0')
  git=subprocess.run(['git','-C',str(p),'rev-parse','HEAD'],capture_output=True,text=True,timeout=8,env=env)
  item['git_rc']=git.returncode
  if not git.returncode: item['revision']=git.stdout.strip()
  item['git_error_class']=next((v for k,v in [('not a git repository','NOT_A_GIT_REPOSITORY'),('dubious ownership','DUBIOUS_OWNERSHIP'),('cannot change to','DIRECTORY_UNAVAILABLE')] if k in git.stderr.lower()),None)
 r['paths'][path]=item
for root in ['/workspace','/dev/shm']:
 p=pathlib.Path(root)
 try: r[root+'_candidates']=[str(x) for x in p.iterdir() if any(s in x.name.lower() for s in ['mega','deepgemm','final-reduce'])][:16]
 except Exception as e: r[root+'_error']=type(e).__name__
print('FOLLOWUP_JSON='+json.dumps(r))
'''

JUMP = r'''
import base64,json,shlex,subprocess
from concurrent.futures import ThreadPoolExecutor
def node(i):
 host='7.248.102.'+str(57+i)
 setup='source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1; export PYTHONDONTWRITEBYTECODE=1; python3 -c '+shlex.quote(CONTAINER)
 command='docker exec deepep_test bash -lc '+shlex.quote(setup)
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','StrictHostKeyChecking=accept-new','root@'+host,command],capture_output=True,text=True,timeout=65)
  r={'node':i,'rc':p.returncode}
  for line in p.stdout.splitlines():
   if line.startswith('FOLLOWUP_JSON='): r['evidence']=json.loads(line.split('=',1)[1])
  if 'evidence' not in r: r['output_present']=bool(p.stdout);r['stderr_present']=bool(p.stderr)
  return r
 except Exception as e: return {'node':i,'error_type':type(e).__name__}
with ThreadPoolExecutor(max_workers=4) as pool: results=list(pool.map(node,range(8)))
print(json.dumps({'nodes':results}))
'''

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 # Encode the container body too: only ASCII launchers cross SSH shell boundaries.
 encoded=base64.b64encode(CONTAINER.encode()).decode('ascii')
 container_launcher='import base64;exec(base64.b64decode("'+encoded+'"))'
 jump='CONTAINER='+repr(container_launcher)+'\n'+JUMP
 encoded=base64.b64encode(jump.encode()).decode('ascii')
 launcher='import base64;exec(base64.b64decode("'+encoded+'"))'
 data=json.loads(run_jump(args,'python3 -c '+shlex.quote(launcher),timeout=170))
 saved=Path('runs')/'megamoe-pod-env-connect'/'4'/'execution'/'stdout.log'
 old=json.loads(saved.read_text(encoding='utf-8'))
 occupancy=[]
 for n in old.get('nodes',[]):
  if n.get('node') not in [6,7]: continue
  for card in n.get('evidence',{}).get('cards',[]):
   evidence=card.get('evidence') or {}
   raw=evidence.get('out','')
   occupancy.append({'node':n['node'],'index':card['index'],'rc':card.get('rc'),'saved_truncated':evidence.get('truncated'),'no_process_marker':'No process in device.' in raw,'process_id_marker':'Process id' in raw,'table_header_present':'PID' in raw or 'Process' in raw})
 data['saved_nonidle_details']=occupancy
 output=json.dumps(data,separators=(',',':'))
 assert len(output.encode())<24000
 print(output)

if __name__=='__main__': main()
