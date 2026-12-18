"""Launch the prepared comparison only when explicitly dispatched; preserve partial results."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shlex
import sys
import tempfile
import time

from plan import MAIN,REV,SIZES,batches

COLLECT=r'''
import json,pathlib
base=pathlib.Path('/dev/shm')/(RUN+'-node'+str(NODE))/LABEL
records=[json.loads(p.read_text()) for p in base.glob('rank*.json')]
print(json.dumps(dict(node=NODE,records=records,stages=sorted(set(r.get('stage','unknown') for r in records)))))
'''
VERIFY=r'''
import concurrent.futures,hashlib,json,pathlib,shlex,subprocess
CPU=r"""
import hashlib,json,pathlib
root=pathlib.Path('/dev/shm/small-bs-clean-e5b6781b-node'+str(NODE))
for proc in pathlib.Path('/proc').glob('[0-9]*/environ'):
 try:env=proc.read_bytes().split(b'\0')
 except OSError:continue
 assert not any(v.startswith(b'MEGAMOE_TEST_ROOT=') and (b'small-bs-clean-e5b6781b-node' in v or b'combine-slice-e5b6781b-node' in v) for v in env),'OWN_WORKER_ACTIVE'
prepared=json.loads((root/'prepared.json').read_text())
assert prepared['worker_sha256']==WORKER_HASH
assert prepared['helper_sha256']==HELPER_HASHES
assert hashlib.sha256((root/'worker.py').read_bytes()).hexdigest()==WORKER_HASH
for name,digest in HELPER_HASHES.items():assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
for package in PACKAGES:
 source=root/(package['label']+'-'+package['revision'][:7])
 assert (source/'revision.txt').read_text().strip()==package['revision']
 libs=list((source/'src/deep_gemm').glob('_C*.so'));assert len(libs)==1 and hashlib.sha256(libs[0].read_bytes()).hexdigest()==package['binary_sha256']
 for name,digest in package['source_hashes'].items():
  path=source/'src'/name
  assert not path.exists() if digest is None else hashlib.sha256(path.read_bytes()).hexdigest()==digest
references=json.loads((root/'reference-manifest.json').read_text());assert len(references)==96
golden=pathlib.Path('/dev/shm')/('startup-opt-e5b6781b-20261214-1-node'+str(NODE))/'golden-main'
assert all(hashlib.sha256((golden/name).read_bytes()).hexdigest()==digest for name,digest in references)
print(json.dumps(dict(node=NODE,verified=True,owned_remaining=0)))
"""
def one(node):
 code='NODE='+str(node)+'\nWORKER_HASH='+repr(WORKER_HASH)+'\nHELPER_HASHES='+repr(HELPER_HASHES)+'\nPACKAGES='+repr(PACKAGES)+'\n'+CPU
 command=shlex.join(['docker','exec','-i','deepep_test','/usr/local/python3.12.13/bin/python3','-B','-'])
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),command],input=code,text=True,capture_output=True,timeout=70)
 assert p.returncode==0,'PRELAUNCH_INTEGRITY_OR_OWNERSHIP_FAILED_NODE_'+str(node)
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps(dict(ready=len(nodes)==8 and all(n['verified'] for n in nodes),nodes=nodes)))
'''


def invoke(args,code,timeout,run_id=None):
    from pod_probe import run_jump
    compile(code,'clean-comparison-remote','exec')
    command='python3 -' if run_id is None else shlex.join(['env','MEGAMOE_CONTROLLER_RUN_ID='+run_id,'MEGAMOE_CONTROLLER_BATCH=1','python3','-'])
    with tempfile.TemporaryFile() as stream:
        stream.write(code.encode());stream.seek(0)
        return json.loads(run_jump(args,command,input_file=stream,timeout=timeout))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args=json.loads(Path(parser.parse_args().args_file).read_text())
    root=Path.cwd();here=Path(__file__).resolve().parent;sys.path.insert(0,str(here.parent/'mega_env'))
    source=root/'runs/small-bs-clean-prepare-deploy/1/execution'
    assert json.loads((source/'script-source.json').read_text())['commit']=='6d31dcc65ae7beb722b75d506b30467bc9ba38fa'
    driver=json.loads((source/'execution.json').read_text());assert driver['status']=='EXITED' and driver['exit_code']==0
    prepared=json.loads((root/'small-bs-clean-20261218-prepare-deploy.json').read_text())
    assert prepared['ready'] and not prepared['npu_started'] and len(prepared['nodes'])==8
    worker_hash=hashlib.sha256((here/'worker.py').read_bytes()).hexdigest()
    helpers={name:hashlib.sha256((here/name).read_bytes()).hexdigest() for name in ['plan.py','runtime.py','supervisor.py','host.py','lock_holder.py']}
    assert all(n['worker_sha256']==worker_hash and n['helper_sha256']==helpers for n in prepared['nodes'])
    packages=prepared['packages'];assert [(p['label'],p['revision']) for p in packages]==[('main',MAIN),('candidate',REV)]
    output=root/'small-bs-clean-20261218-full.json';assert not output.exists(),'READ_PRIOR_STATE_BEFORE_RESUMING'
    verified=invoke(args,'WORKER_HASH='+repr(worker_hash)+'\nHELPER_HASHES='+repr(helpers)+'\nPACKAGES='+repr(packages)+'\n'+VERIFY,100)
    assert verified['ready']
    spec=importlib.util.spec_from_file_location('clean_status_engine',here.parent/'hybrid_bench/run.py');engine=importlib.util.module_from_spec(spec);spec.loader.exec_module(engine)
    audit=root/'small-bs-clean-20261218-audit';assert not audit.exists();audit.mkdir()
    report=dict(main=MAIN,revision=REV,results=[],completed_keys=[],attempts=[],failed_jobs=[],all_finished_owned_remaining_zero=True)
    queue=batches();deadline=time.monotonic()+5400;attempt=0
    def save(state):
        report['state']=state;report['pending_jobs']=queue[:];output.write_text(json.dumps(report))
        keys=['group','bs','p50_us','p95_us','batch_mean_max_rank_us','correctness','bitwise_reference','max_diff','urma_rows_correct','interference_detected']
        summary=dict(state=state,main=MAIN,revision=REV,completed_keys=report['completed_keys'],results=[{k:r[k] for k in keys if k in r} for r in report['results']],failed_jobs=report['failed_jobs'],pending_jobs=[j['id'] for j in queue],all_finished_owned_remaining_zero=report['all_finished_owned_remaining_zero'])
        encoded=json.dumps(summary,separators=(',',':'));assert len(encoded.encode())<16000
        (audit/'summary.json').write_text(encoded);return encoded
    save('WAITING_IDLE')
    while queue:
        remaining=int(deadline-time.monotonic())
        if remaining<600:print(save('AUTO_BUDGET_ENDED'));raise SystemExit(1)
        job=queue.pop(0);attempt+=1;run_id='small-bs-clean-e5b6781b-20261218-a'+str(attempt)
        (audit/'active.json').write_text(json.dumps(dict(run_id=run_id,job=job,attempt=attempt)))
        code='RUN_ID='+repr(run_id)+'\nATTEMPT='+str(attempt)+'\nPORT_BASE=63000\nWAIT_BUDGET='+str(min(900,remaining-600))+'\nPLAN_SOURCE='+repr((here/'plan.py').read_text())+'\nNPU_SOURCE='+repr(engine.NPU_SOURCE)+'\nSUPERVISOR='+repr((here/'supervisor.py').read_text())+'\nHOST='+repr((here/'host.py').read_text())+'\nCOLLECT='+repr(COLLECT)+'\nJOB='+repr(job)+'\nLOCK_HOLDER='+repr((here/'lock_holder.py').read_text())+'\n'+(here/'runtime.py').read_text()
        current=invoke(args,code,min(remaining+60,1600),run_id)
        (audit/(run_id+'.json')).write_text(json.dumps(current));report['last_attempt']=current
        report['attempts'].append(dict(job=job['id'],run_id=run_id,state=current['state'],sizes=job['sizes'],npu_window_seconds=current.get('npu_window_seconds'),results=len(current['results'])))
        if current['state']=='CLEANUP_UNCONFIRMED':
            report['all_finished_owned_remaining_zero']=False;queue.insert(0,job);print(save('CLEANUP_UNCONFIRMED'));raise SystemExit(1)
        if current['state'] in ['LOCK_NOT_ACQUIRED','FRESH_GATE_NOT_IDLE','WAITING_IDLE_WINDOW_ENDED']:
            queue.insert(0,job);print(save(current['state']));raise SystemExit(1)
        for row in current['results']:
            key=row['group']+'/bs'+str(row['bs']);assert key not in report['completed_keys']
            report['results'].append(row);report['completed_keys'].append(key)
        if current['state']!='JOB_COMPLETE':report['failed_jobs'].append(dict(job=job['id'],state=current['state']))
        save('CONTINUING')
    complete=len(report['completed_keys'])==12
    print(save('BATCH_COMPLETE' if complete else 'PARTIAL_COMPLETE'))
    if not complete:raise SystemExit(1)


if __name__=='__main__':main()
