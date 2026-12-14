"""Relocate this task's node-1 runtime to executable shared memory, then run its batch."""
import argparse,importlib.util,json,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

CPU=r'''
import hashlib,json,os,pathlib,shutil,subprocess,sys
old=pathlib.Path('/workspace/small-bs-opt-e5b6781b-node1')
new=pathlib.Path('/dev/shm/small-bs-opt-e5b6781b-node1')
v=os.statvfs('/dev/shm');assert not(v.f_flag & os.ST_NOEXEC),'SHM_NOEXEC'
assert v.f_bavail*v.f_frsize>2*1024**3,'SHM_SPACE_LOW'
packages=[('main','d488218','caa814a04e6beb3ae752e0ee143ba6278cf5bad46593ae96fc31ce0ef8cf8685'),('pull4','cb8f76b','6c29d64873da6a125a52ff070712b00a106d16fcd9b7193b2cb68d21cf81e8a1'),('candidate','39dac28','c3f7a0dffb6703a56d7ac1600d18244b6e3c982dd545e5c2350a20ff5c1d02a5')]
if not (new/'relocated-ready.json').is_file():
 assert not new.exists(),'INCOMPLETE_RELOCATION_INSPECT_FIRST'
 shutil.copytree(old,new,symlinks=False)
rows=[]
for label,short,want in packages:
 source=new/(label+'-'+short)/'src'
 library,=list((source/'deep_gemm').glob('_C*.so'))
 assert hashlib.sha256(library.read_bytes()).hexdigest()==want,'BINARY_HASH_CHANGED'
 code='import deep_gemm,pathlib;assert pathlib.Path(deep_gemm.__file__).resolve().parent==pathlib.Path.cwd()/"deep_gemm"'
 q=subprocess.run([sys.executable,'-B','-c',code],cwd=source,capture_output=True,text=True,timeout=30)
 assert q.returncode==0,'RELOCATED_IMPORT_FAILED_'+label
 rows.append({'label':label,'binary_sha256':want,'import_ok':True})
assert (new/'worker.py').is_file(),'WORKER_MISSING'
(new/'tmp').mkdir(exist_ok=True)
report={'node':1,'runtime_root':str(new),'free_bytes':v.f_bavail*v.f_frsize,'noexec':False,'packages':rows,'original_preserved':True,'npu_started':False}
(new/'relocated-ready.json').write_text(json.dumps(report))
print(json.dumps(report))
'''
JUMP=r'''
import json,shlex,subprocess
command=shlex.join(['docker','exec','-i','deepep_test','bash','-lc','source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1;export PYTHONDONTWRITEBYTECODE=1;python3 -'])
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.58',command],input=CPU,text=True,capture_output=True,timeout=135)
if p.returncode==0:print(p.stdout.strip())
else:
 lines=[line[:250] for line in p.stderr.splitlines() if line.startswith(('AssertionError:','OSError:','FileNotFoundError:'))][-3:]
 print(json.dumps({'node':1,'rc':p.returncode,'errors':lines}))
'''
def configured_runner():
 spec=importlib.util.spec_from_file_location('small_bs_opt_runner',Path(__file__).with_name('run.py'))
 runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
 original=runner.jump_source
 def jump():
  source=original()
  needle="root=BASE+str(i);cfg="
  assert source.count(needle)==1,'RUNNER_ROOT_ANCHOR_CHANGED'
  return source.replace(needle,"root=('/dev/shm/' if i==1 else '/workspace/')+'small-bs-opt-e5b6781b-node'+str(i);cfg=")
 runner.jump_source=jump
 supervisor=runner.engine.SUPERVISOR
 assert supervisor.count('env=dict(os.environ)')==1
 supervisor=supervisor.replace('env=dict(os.environ)',"(root/'tmp').mkdir(exist_ok=True)\nenv=dict(os.environ,TMPDIR=str(root/'tmp'),TMP=str(root/'tmp'),TEMP=str(root/'tmp'))")
 compile(supervisor,'relocated-supervisor','exec');compile(jump(),'relocated-jump','exec')
 runner.engine.SUPERVISOR=supervisor
 return runner
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 saved=json.loads((Path.cwd()/'small-bs-opt-deploy-report.json').read_text())
 assert len(saved['nodes'])==8 and all('packages' in n for n in saved['nodes'] if n['node']!=1),'OTHER_NODES_NOT_READY'
 connection={k:args[k] for k in ['jump','port']}
 with tempfile.TemporaryFile() as stream:
  stream.write(('CPU='+repr(CPU)+'\n'+JUMP).encode());stream.seek(0)
  report=json.loads(run_jump(connection,'python3 -',input_file=stream,timeout=155))
 (Path.cwd()/'small-bs-opt-node1-relocation.json').write_text(json.dumps(report))
 if not report.get('packages'):
  print(json.dumps(report));raise SystemExit(1)
 runner=configured_runner();runner.main()
if __name__=='__main__':main()
