"""Verify the rejected timing attempt, update only the worker, and continue remaining sessions."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

CPU = r'''
import hashlib,json,pathlib,re
root=pathlib.Path('/dev/shm/combine-slice-e5b6781b-node'+str(NODE))
for path in pathlib.Path('/proc').glob('[0-9]*/environ'):
 try:env=path.read_bytes().split(b'\0')
 except (OSError,ValueError):continue
 assert ('MEGAMOE_TEST_ROOT='+str(root)).encode() not in env,'OWN_WORKER_STILL_ACTIVE'
base=pathlib.Path('/dev/shm')/(SOURCE_RUN+'-node'+str(NODE))/'candidate_a1'
text=(base/'worker.log').read_text()
runtime=[s.strip() for s in text.splitlines() if s.strip().startswith('RuntimeError:')]
assert runtime and all(s=='RuntimeError: G1/bs32: missed clock-align deadline on ranks [58]' for s in runtime)
assert not re.search(r'AssertionError:|ValueError:|TypeError:|NameError:|Segmentation fault|MISMATCH|kernel execution failed',text)
assert not list(base.glob('rank*.json')) and not (base/'cleanup-events.jsonl').exists()
records=[json.loads(p.read_text()) for p in base.glob('progress-rank*.json')]
assert sorted(r['rank'] for r in records)==list(range(NODE*8,NODE*8+8))
assert all(r['stage']=='G1/bs32/timer0_measurement' and r['cases']==[] and r['complete'] is False and r['revision']==PACKAGES[1]['revision'] for r in records)
for package in PACKAGES:
 folder=root/(package['label']+'-'+package['revision'][:7])
 assert (folder/'revision.txt').read_text().strip()==package['revision']
 libs=list((folder/'src/deep_gemm').glob('_C*.so'))
 assert len(libs)==1 and hashlib.sha256(libs[0].read_bytes()).hexdigest()==package['binary_sha256']
 for name,want in package['source_hashes'].items():
  path=folder/'src'/name
  assert (not path.exists()) if want is None else hashlib.sha256(path.read_bytes()).hexdigest()==want
old=root/'worker_slice.py'
assert hashlib.sha256(old.read_bytes()).hexdigest() in ['af9f1a8e340fb8a2f9a33aa0cc60492d82b0f2b7c6dcd56cf77f49356bf94005',NEW_HASH]
compile(WORKER,'worker_slice.py','exec')
if hashlib.sha256(old.read_bytes()).hexdigest()!=NEW_HASH:
 (root/'worker_slice.before-clock-retry.py').write_bytes(old.read_bytes())
 temporary=root/'worker_slice.clock-next.py';temporary.write_text(WORKER);temporary.replace(old)
prepared=json.loads((root/'prepared.json').read_text());prepared['worker_sha256']=NEW_HASH
(root/'prepared.json').write_text(json.dumps(prepared))
print(json.dumps(dict(prepared,deadline_failure_verified=True)))
'''
REMOTE = r'''
import concurrent.futures,json,subprocess
def one(node):
 code='NODE='+str(node)+'\nSOURCE_RUN='+repr(SOURCE_RUN)+'\nPACKAGES='+repr(PACKAGES)+'\nWORKER='+repr(WORKER)+'\nNEW_HASH='+repr(NEW_HASH)+'\n'+CPU
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -B -'],input=code,text=True,capture_output=True,timeout=45)
 assert p.returncode==0,'CLOCK_RETRY_WORKER_UPDATE_FAILED_NODE_'+str(node)
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps(dict(ready=len(nodes)==8,source_run_id=SOURCE_RUN,nodes=nodes,npu_started=False)))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args_path=parser.parse_args().args_file;args=json.loads(Path(args_path).read_text())
    assert args['resume_external'] and args['resume_from_iteration']==7
    root=Path.cwd();here=Path(__file__).resolve().parent
    old_execution=root/'runs/combine-slice-run/7/execution'
    assert json.loads((old_execution/'script-source.json').read_text())['commit']=='041be45649708240de674c01b2ab5bea276a0eea'
    driver=json.loads((old_execution/'execution.json').read_text());assert driver['status']=='EXITED' and driver['exit_code']==1
    prior=json.loads((root/'combine-slice-full.json').read_text());last=prior['last_attempt']
    assert last['run_id']=='combine-slice-e5b6781b-20261215-observe-r2-a1'
    assert all(n['rc']==1 and n['owned_remaining']==0 and n['monitor_policy']=='record_only_after_launch' for n in last['workers'][-1]['nodes'])
    sys.path.insert(0,str(here));spec=importlib.util.spec_from_file_location('slice_clock_retry_runner',here/'run.py')
    runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
    packages=json.loads((here/'packages.json').read_text());worker=(here/'worker.py').read_text();digest=hashlib.sha256(worker.encode()).hexdigest()
    code='SOURCE_RUN='+repr(last['run_id'])+'\nPACKAGES='+repr(packages)+'\nWORKER='+repr(worker)+'\nNEW_HASH='+repr(digest)+'\nCPU='+repr(CPU)+'\n'+REMOTE
    deployment=runner.invoke(args,code,90)
    assert deployment['ready'] and len(deployment['nodes'])==8 and all(n['worker_sha256']==digest and n['deadline_failure_verified'] for n in deployment['nodes'])
    (root/'combine-slice-deploy-before-clock-retry.json').write_text((root/'combine-slice-deploy.json').read_text())
    (root/'combine-slice-clock-retry-update.json').write_text(json.dumps(deployment))
    (root/'combine-slice-deploy.json').write_text(json.dumps(deployment))
    sys.argv=[str(here/'run.py'),'--args-file',args_path]
    runner.main()


if __name__=='__main__':main()
