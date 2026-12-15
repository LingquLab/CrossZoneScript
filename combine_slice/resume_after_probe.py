"""Resume the formal matrix once after the three-stage BS32 diagnostic passed."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

CPU=r'''
import hashlib,json,math,pathlib
root=pathlib.Path('/dev/shm/combine-slice-e5b6781b-node'+str(NODE))
for path in pathlib.Path('/proc').glob('[0-9]*/environ'):
 try:env=path.read_bytes().split(b'\0')
 except OSError:continue
 assert ('MEGAMOE_TEST_ROOT='+str(root)).encode() not in env,'OWN_WORKER_STILL_ACTIVE'
base=pathlib.Path('/dev/shm/combine-slice-e5b6781b-20261215-native-probe-a1-node'+str(NODE))/'candidate_a1'
records=[json.loads((base/f'rank{rank:04d}.json').read_text()) for rank in range(NODE*8,NODE*8+8)]
assert all(r['complete'] and r['revision']==PACKAGES[1]['revision'] and r['stage']=='COMPLETE' and [d['mode'] for d in r['diagnostics']]==['plain','aligned','pmu_aligned'] for r in records)
assert all(d['correctness'] and d['bitwise_reference'] and d['max_diff']==0 and d['urma_rows_correct'] for r in records for d in r['diagnostics'])
assert all(d['calls']==12 for r in records for d in r['diagnostics'][:2])
assert all(len(r['diagnostics'][2]['samples_us'])==30 and all(math.isfinite(v) and v>0 for v in r['diagnostics'][2]['samples_us']) for r in records)
for package in PACKAGES:
 folder=root/(package['label']+'-'+package['revision'][:7])
 assert (folder/'revision.txt').read_text().strip()==package['revision']
 libs=list((folder/'src/deep_gemm').glob('_C*.so'));assert len(libs)==1 and hashlib.sha256(libs[0].read_bytes()).hexdigest()==package['binary_sha256']
 for name,want in package['source_hashes'].items():
  p=folder/'src'/name
  assert (not p.exists()) if want is None else hashlib.sha256(p.read_bytes()).hexdigest()==want
old=root/'worker_slice.py';digest=hashlib.sha256(old.read_bytes()).hexdigest()
assert digest in ['4bbe012add652dc0d0981b66f52bce5bd3c9d189e119fc646585426144de0bb3',NEW_HASH]
compile(WORKER,'worker_slice.py','exec')
if digest!=NEW_HASH:
 (root/'worker_slice.before-after-probe.py').write_bytes(old.read_bytes())
 temporary=root/'worker_slice.after-probe.next.py';temporary.write_text(WORKER);temporary.replace(old)
prepared=json.loads((root/'prepared.json').read_text());prepared['worker_sha256']=NEW_HASH
(root/'prepared.json').write_text(json.dumps(prepared))
print(json.dumps(dict(prepared,probe_verified_ranks=8)))
'''
REMOTE=r'''
import concurrent.futures,json,subprocess
def one(node):
 code='NODE='+str(node)+'\nPACKAGES='+repr(PACKAGES)+'\nWORKER='+repr(WORKER)+'\nNEW_HASH='+repr(NEW_HASH)+'\n'+CPU
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -B -'],input=code,text=True,capture_output=True,timeout=40)
 assert p.returncode==0,'AFTER_PROBE_WORKER_UPDATE_FAILED_NODE_'+str(node)
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps(dict(ready=len(nodes)==8,nodes=nodes,npu_started=False)))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args_path=parser.parse_args().args_file;args=json.loads(Path(args_path).read_text())
    assert args['resume_external'] and args['resume_from_iteration']==8
    root=Path.cwd();here=Path(__file__).resolve().parent
    execution=root/'runs/combine-slice-native-probe/1/execution'
    assert json.loads((execution/'script-source.json').read_text())['commit']=='e1546248a22351ee9b61aa52c989a31e6d98c315'
    driver=json.loads((execution/'execution.json').read_text());assert driver['status']=='EXITED' and driver['exit_code']==0
    probe=json.loads((root/'combine-slice-native-probe-report.json').read_text())
    assert probe['state']=='DIAGNOSTIC_COMPLETE' and len(probe['workers'])==1 and len(probe['workers'][0]['nodes'])==8
    assert all(n['rc']==0 and n['owned_remaining']==0 for n in probe['workers'][0]['nodes'])
    sys.path.insert(0,str(here));spec=importlib.util.spec_from_file_location('slice_after_probe_runner',here/'run.py')
    runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
    worker=(here/'worker.py').read_text();digest=hashlib.sha256(worker.encode()).hexdigest()
    code='PACKAGES='+repr(json.loads((here/'packages.json').read_text()))+'\nWORKER='+repr(worker)+'\nNEW_HASH='+repr(digest)+'\nCPU='+repr(CPU)+'\n'+REMOTE
    deployment=runner.invoke(args,code,80)
    assert deployment['ready'] and all(n['worker_sha256']==digest and n['probe_verified_ranks']==8 for n in deployment['nodes'])
    deployment['source_run_id']='combine-slice-e5b6781b-20261215-clock-retry-a1'
    (root/'combine-slice-deploy-before-after-probe.json').write_text((root/'combine-slice-deploy.json').read_text())
    (root/'combine-slice-after-probe-update.json').write_text(json.dumps(deployment))
    (root/'combine-slice-deploy.json').write_text(json.dumps(deployment))
    sys.argv=[str(here/'run.py'),'--args-file',args_path];runner.main()


if __name__=='__main__':main()
