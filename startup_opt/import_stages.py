"""Record import stages on task-owned shared memory; no NPU workload."""
import argparse,json,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
CPU=r'''
import hashlib,json,os,pathlib,subprocess,sys,time
root=pathlib.Path('/dev/shm/small-bs-opt-e5b6781b-node1')
probe=root/'import-stages';probe.mkdir(exist_ok=True)
tmp=root/'tmp';tmp.mkdir(exist_ok=True)
env=dict(os.environ,TMPDIR=str(tmp),TMP=str(tmp),TEMP=str(tmp),PYTHONDONTWRITEBYTECODE='1')
child=r"""
import json,os,pathlib,sys
record=pathlib.Path(sys.argv[1]);events=[]
def mark(stage,**kwargs):
 events.append(dict(stage=stage,**kwargs))
 with record.open('w') as f:
  json.dump(events,f);f.flush();os.fsync(f.fileno())
mark('python_entered',python=sys.executable,version=sys.version.split()[0])
try:
 import torch
 mark('torch_imported',version=torch.__version__)
 import torch_npu
 mark('torch_npu_imported',version=torch_npu.__version__)
 import deep_gemm
 mark('deep_gemm_imported',file=deep_gemm.__file__,extension=deep_gemm._C.__file__)
 import hashlib
 mark('completed',sha256=hashlib.sha256(pathlib.Path(deep_gemm._C.__file__).read_bytes()).hexdigest())
 os.write(1,b'IMPORT_STAGES_COMPLETED\n')
except BaseException as e:
 mark('exception',type=type(e).__name__,code=e.code if isinstance(e,SystemExit) and isinstance(e.code,(int,type(None))) else None)
 raise
"""
rows=[]
for label,sha in [('startup','0fd0efd747076001daa28d2f18e06c4a1af2224c'),('pull4','cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6')]:
 source=root/(label+'-'+sha[:7])/'src';record=probe/(label+'-'+str(time.time_ns())+'.json')
 r={'label':label,'interpreter':sys.executable}
 try:
  q=subprocess.run(['/usr/local/python3.12.13/bin/python3','-B','-c',child,str(record)],cwd=source,env=env,capture_output=True,text=True,timeout=45)
  r.update(rc=q.returncode,stdout_bytes=len(q.stdout.encode()),stderr_bytes=len(q.stderr.encode()),completed_marker='IMPORT_STAGES_COMPLETED' in q.stdout)
  r['signals']=[s for s in ['No space left on device','Permission denied','ModuleNotFoundError','ImportError','RuntimeError','SystemExit','Segmentation fault'] if s.lower() in (q.stdout+q.stderr).lower()]
 except subprocess.TimeoutExpired:r['timeout']=True
 r['stages']=json.loads(record.read_text()) if record.exists() else []
 rows.append(r)
print('IMPORT_DIAGNOSTIC_JSON='+json.dumps({'node':1,'npu_started':False,'packages':rows}))
'''
JUMP=r'''
import json,shlex,subprocess
shell='source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1;export PYTHONDONTWRITEBYTECODE=1 TMPDIR=/dev/shm TMP=/dev/shm TEMP=/dev/shm; /usr/local/python3.12.13/bin/python3 -'
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.58',shlex.join(['docker','exec','-i','deepep_test','bash','-lc',shell])],input=CPU,text=True,capture_output=True,timeout=115)
lines=[l.split('=',1)[1] for l in p.stdout.splitlines() if l.startswith('IMPORT_DIAGNOSTIC_JSON=')]
assert p.returncode==0 and len(lines)==1,'IMPORT_DIAGNOSTIC_REMOTE_FAILED'
print(json.dumps(json.loads(lines[0])))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 with tempfile.TemporaryFile() as f:
  f.write(('CPU='+repr(CPU)+'\n'+JUMP).encode());f.seek(0)
  result=json.loads(run_jump(args,'python3 -',input_file=f,timeout=130))
 (Path.cwd()/'startup-opt-import-stages.json').write_text(json.dumps(result))
 print(json.dumps(result,separators=(',',':')))
if __name__=='__main__':main()
