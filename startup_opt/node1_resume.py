"""Verify node 1 imports with a tagged result, then start the already prepared batch."""
import argparse,importlib.util,json,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

CPU=r'''
import hashlib,json,os,pathlib,subprocess,sys
root=pathlib.Path('/dev/shm/small-bs-opt-e5b6781b-node1');tmp=root/'tmp';tmp.mkdir(exist_ok=True)
v=os.statvfs(root);assert v.f_bavail*v.f_frsize>2*1024**3 and not(v.f_flag & os.ST_NOEXEC),'RUNTIME_FILESYSTEM_UNAVAILABLE'
env=dict(os.environ,TMPDIR=str(tmp),TMP=str(tmp),TEMP=str(tmp),PYTHONDONTWRITEBYTECODE='1')
rows=[]
for label,sha,want in [('startup','0fd0efd747076001daa28d2f18e06c4a1af2224c','d17de7add110126b5d79175d1d3dc0b40f0a719e02dd2b742a6a73ced91f8e46'),('pull4','cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6','6c29d64873da6a125a52ff070712b00a106d16fcd9b7193b2cb68d21cf81e8a1')]:
 source=root/(label+'-'+sha[:7])/'src'
 assert (source.parent/'revision.txt').read_text().strip()==sha,'REVISION_MISMATCH'
 code='import pathlib,hashlib,json,deep_gemm; p=pathlib.Path(deep_gemm._C.__file__); assert pathlib.Path(deep_gemm.__file__).resolve().parent==pathlib.Path.cwd()/"deep_gemm"; print("DEPLOY_IMPORT_JSON="+json.dumps(dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest())))'
 p=subprocess.run([sys.executable,'-B','-c',code],cwd=source,env=env,capture_output=True,text=True,timeout=45)
 assert p.returncode==0,'IMPORT_FAILED_'+label
 tagged=[line.split('=',1)[1] for line in p.stdout.splitlines() if line.startswith('DEPLOY_IMPORT_JSON=')]
 assert len(tagged)==1,'MISSING_TAGGED_IMPORT_RESULT_'+label
 evidence=json.loads(tagged[0]);assert evidence['sha256']==want,'IMPORTED_BINARY_HASH_MISMATCH'
 rows.append({'label':label,'revision':sha,'binary_sha256':want})
assert (root/'worker_startup.py').is_file(),'STARTUP_WORKER_MISSING'
report={'node':1,'root':str(root),'packages':rows,'free_bytes':v.f_bavail*v.f_frsize,'tmpdir':str(tmp),'noexec':False}
(root/'deploy-startup.json').write_text(json.dumps(report))
print('DEPLOY_READY_JSON='+json.dumps(report))
'''
JUMP=r'''
import json,shlex,subprocess
shell='source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1;export PYTHONDONTWRITEBYTECODE=1 TMPDIR=/dev/shm TMP=/dev/shm TEMP=/dev/shm;python3 -'
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.58',shlex.join(['docker','exec','-i','deepep_test','bash','-lc',shell])],input=CPU,text=True,capture_output=True,timeout=115)
if p.returncode==0:
 tagged=[line.split('=',1)[1] for line in p.stdout.splitlines() if line.startswith('DEPLOY_READY_JSON=')]
 assert len(tagged)==1,'MISSING_DEPLOY_RESULT'
 print(json.dumps(json.loads(tagged[0])))
else:
 errors=[line[:300] for line in p.stderr.splitlines() if line.startswith(('AssertionError:','OSError:','FileNotFoundError:'))][-3:]
 print(json.dumps({'node':1,'rc':p.returncode,'errors':errors}))
'''

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['run_id']=='startup-opt-e5b6781b-20261214-1' and args['batch']==1
 path=Path.cwd()/'startup-opt-deploy-report.json';saved=json.loads(path.read_text())
 assert len(saved['nodes'])==8 and all('packages' in row for row in saved['nodes'] if row['node']!=1),'OTHER_NODES_NOT_VERIFIED'
 with tempfile.TemporaryFile() as f:
  f.write(('CPU='+repr(CPU)+'\n'+JUMP).encode());f.seek(0)
  node=json.loads(run_jump(args,'python3 -',input_file=f,timeout=130))
 (Path.cwd()/'startup-opt-node1-recheck.json').write_text(json.dumps(node))
 if 'packages' not in node:
  print(json.dumps(node));raise SystemExit(1)
 saved['nodes']=[node if row['node']==1 else row for row in saved['nodes']]
 saved['ready']=all(len(row.get('packages',[]))==2 for row in saved['nodes']);assert saved['ready']
 path.write_text(json.dumps(saved))
 spec=importlib.util.spec_from_file_location('startup_runner',Path(__file__).with_name('run.py'))
 runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
 runner.main()

if __name__=='__main__':main()
