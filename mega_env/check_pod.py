"""Read-only MegaMoE Pod inspection using the previously verified auth helper."""
import argparse
import base64
import json
from pathlib import Path
import shlex
import sys

from pod_probe import run_jump

CONTAINER_PY = r'''
import ast, importlib, importlib.util, json, os, pathlib, shutil, subprocess, sys
r = {'python': sys.executable, 'python_version': sys.version.split()[0]}
for key in ['ASCEND_HOME_PATH', 'ASCEND_TOOLKIT_HOME', 'ASCEND_OPP_PATH']:
 r[key] = os.environ.get(key)
for name in ['torch', 'torch_npu', 'deep_gemm', 'numpy']:
 try:
  m = importlib.import_module(name)
  r[name] = {'import': True, 'version': str(getattr(m, '__version__', 'unknown')), 'file': getattr(m, '__file__', None)}
 except Exception as e:
  r[name] = {'import': False, 'error_type': type(e).__name__}
for name in ['bisheng', 'cmake', 'ninja']:
 r[name] = shutil.which(name)
root = pathlib.Path('/workspace/final-reduce-6989/src')
r['deployment_exists'] = root.is_dir()
test = root / 'tests/test_mega_moe.py'
r['test_exists'] = test.is_file()
if test.is_file():
 try: ast.parse(test.read_text()); r['test_syntax'] = True
 except Exception as e: r['test_syntax'] = type(e).__name__
def git(*args):
 p=subprocess.run(['git','-C',str(root),*args],capture_output=True,text=True,timeout=10,env=dict(os.environ,GIT_OPTIONAL_LOCKS='0'))
 return {'rc':p.returncode,'value':p.stdout[:1600]}
r['revision']=git('rev-parse','HEAD')
r['worktree']=git('status','--porcelain','-uno')
r['uburma_exists']=pathlib.Path('/dev/uburma').exists()
r['device_files']=[str(p) for p in sorted(pathlib.Path('/dev').glob('davinci*'))]
print('MEGAMOE_ENV_JSON='+json.dumps(r))
'''

HOST_PY = r'''
import json, pathlib, subprocess, shlex, os
from concurrent.futures import ThreadPoolExecutor
def cmd(argv, seconds=12, limit=1800):
 try:
  p=subprocess.run(argv,capture_output=True,text=True,timeout=seconds)
  return {'rc':p.returncode,'out':p.stdout[:limit],'stderr_present':bool(p.stderr),'truncated':len(p.stdout)>limit}
 except Exception as e: return {'error_type':type(e).__name__}
r={'hostname':pathlib.Path('/proc/sys/kernel/hostname').read_text().strip(),'user':cmd(['id','-un']), 'host_disk':cmd(['df','-Pk','/tmp'])}
r['container']=cmd(['docker','inspect','--format','{{.State.Status}}','deepep_test'])
r['driver_version']=cmd(['cat','/usr/local/Ascend/driver/version.info'],limit=1600)
def card(i):
 x=cmd(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(i)],seconds=10,limit=2200)
 raw=x.get('out','')
 idle=x.get('rc')==0 and 'No process in device.' in raw and 'Process id' not in raw
 if len(raw)>500: x['out']=raw[:500]; x['truncated']=True
 return {'index':i,'idle_marker_confirmed':idle,'rc':x.get('rc'),'evidence':None if idle else x}
with ThreadPoolExecutor(max_workers=4) as pool: r['cards']=list(pool.map(card,range(8)))
if pathlib.Path('/proc/sys/kernel/hostname').read_text().strip().endswith('-25'):
 r['npu_info']=cmd(['/usr/local/sbin/npu-smi','info'],seconds=15,limit=7500)
if r['container'].get('out','').strip()=='running':
 shell='set +e; if test -f /opt/deepgemm-ep64/etc/worker-env.sh; then source /opt/deepgemm-ep64/etc/worker-env.sh >/dev/null 2>&1; printf "WORKER_ENV_RC=%s\\n" "$?"; else source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1; printf "CANN_ENV_RC=%s\\n" "$?"; fi; export PYTHONDONTWRITEBYTECODE=1; cd /workspace/final-reduce-6989/src || exit 8; python3 -c '+shlex.quote(CONTAINER_PY)
 r['container_environment']=cmd(['docker','exec','deepep_test','bash','-lc',shell],seconds=65,limit=6500)
 r['container_disk']=cmd(['docker','exec','deepep_test','df','-Pk','/tmp','/dev/shm','/workspace'])
 r['cann_realpath']=cmd(['docker','exec','deepep_test','readlink','-f','/usr/local/Ascend/ascend-toolkit/latest'])
 r['toolkit_metadata']=cmd(['docker','exec','deepep_test','bash','-lc','for f in /usr/local/Ascend/ascend-toolkit/latest/version.cfg /usr/local/Ascend/ascend-toolkit/latest/version.info; do if test -f "$f"; then head -c 1400 "$f"; fi; done'],limit=2800)
print(json.dumps(r))
'''

JUMP_PY = r'''
import base64, json, re, shlex, subprocess
from concurrent.futures import ThreadPoolExecutor
def node(i):
 host='7.248.102.'+str(57+i)
 try:
  encoded=base64.b64encode(HOST_PY.encode()).decode('ascii')
  launcher='import base64;exec(base64.b64decode("'+encoded+'"))'
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','StrictHostKeyChecking=accept-new','root@'+host,'python3 -c '+shlex.quote(launcher)],capture_output=True,text=True,timeout=120)
  result={'node':i,'host':host,'ssh_rc':p.returncode}
  if p.returncode:
   result['error']='NODE_SSH_OR_REMOTE_FAILED'
   result['error_signals']=[s for s in ['Permission denied','Connection timed out','SyntaxError','NameError','TypeError','FileNotFoundError','ModuleNotFoundError','command not found'] if s.lower() in p.stderr.lower()]
   result['exception_lines']=[line[:300] for line in p.stderr.splitlines() if re.match(r'^(?:SyntaxError|NameError|TypeError|FileNotFoundError|ModuleNotFoundError|AttributeError):',line)][-2:]
  else:
   try: result['evidence']=json.loads(p.stdout)
   except Exception: result['error']='REMOTE_OUTPUT_NOT_JSON'
  return result
 except Exception as e: return {'node':i,'host':host,'error_type':type(e).__name__}
with ThreadPoolExecutor(max_workers=4) as pool: results=list(pool.map(node,range(8)))
print(json.dumps({'inspection':'read-only diagnostics; exit zero does not establish environment readiness','nodes':results}))
'''

def main():
 parser=argparse.ArgumentParser()
 parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 host='CONTAINER_PY='+repr(CONTAINER_PY)+'\n'+HOST_PY
 jump='HOST_PY='+repr(host)+'\n'+JUMP_PY
 try:
  encoded=base64.b64encode(jump.encode()).decode('ascii')
  launcher='import base64;exec(base64.b64decode("'+encoded+'"))'
  output=run_jump(args,'python3 -c '+shlex.quote(launcher),timeout=270)
  report=json.loads(output)
 except (Exception,SystemExit) as e:
  print(json.dumps({'stage':'jump_or_report','error_type':type(e).__name__}))
  return 1
 payload=json.dumps(report)
 if len(payload.encode())>60000:
  for node in report.get('nodes',[]):
   evidence=node.get('evidence',{})
   if 'npu_info' in evidence:
    evidence['npu_info']['out']=evidence['npu_info'].get('out','')[:1800]
    evidence['npu_info']['truncated']=True
   for card in evidence.get('cards',[]):
    detail=card.get('evidence')
    if detail:
     detail['out']=detail.get('out','')[:150]
     detail['truncated']=True
  payload=json.dumps(report)
 if len(payload.encode())>60000:
  print(json.dumps({'error':'REPORT_TOO_LARGE','bytes':len(payload.encode())}))
  return 1
 print(payload)
 # Exit zero means the inspection completed, not that an operator ran or devices are idle.
 return 0 if len(report.get('nodes',[]))==8 else 1

if __name__=='__main__':
 sys.exit(main())
