"""Bounded BS32 diagnostic using the preserved candidate and one communication session."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

PREPARE_CPU=r'''
import hashlib,json,pathlib
root=pathlib.Path('/dev/shm/combine-slice-e5b6781b-node'+str(NODE))
for path in pathlib.Path('/proc').glob('[0-9]*/environ'):
 try:env=path.read_bytes().split(b'\0')
 except OSError:continue
 assert ('MEGAMOE_TEST_ROOT='+str(root)).encode() not in env,'OWN_WORKER_STILL_ACTIVE'
assert hashlib.sha256((root/'worker_slice.py').read_bytes()).hexdigest()=='4bbe012add652dc0d0981b66f52bce5bd3c9d189e119fc646585426144de0bb3'
for package in PACKAGES:
 folder=root/(package['label']+'-'+package['revision'][:7])
 assert (folder/'revision.txt').read_text().strip()==package['revision']
 libs=list((folder/'src/deep_gemm').glob('_C*.so'));assert len(libs)==1 and hashlib.sha256(libs[0].read_bytes()).hexdigest()==package['binary_sha256']
 for name,want in package['source_hashes'].items():
  path=folder/'src'/name
  assert (not path.exists()) if want is None else hashlib.sha256(path.read_bytes()).hexdigest()==want
compile(WORKER,'worker_probe.py','exec')
target=root/'worker_probe.py';assert not target.exists(),'PROBE_ALREADY_PREPARED_INSPECT_STATE'
target.write_text(WORKER)
print(json.dumps(dict(node=NODE,ready=True,npu_started=False,worker_sha256=hashlib.sha256(WORKER.encode()).hexdigest())))
'''
PREPARE_REMOTE=r'''
import concurrent.futures,json,subprocess
def one(node):
 code='NODE='+str(node)+'\nPACKAGES='+repr(PACKAGES)+'\nWORKER='+repr(WORKER)+'\n'+CPU
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -B -'],input=code,text=True,capture_output=True,timeout=35)
 assert p.returncode==0,'PROBE_PREPARE_FAILED_NODE_'+str(node)
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps(dict(nodes=nodes,ready=len(nodes)==8)))
'''
TAIL=r'''
        assert all([d['mode'] for d in r['diagnostics']]==['plain','aligned','pmu_aligned'] for r in records)
        assert all(d['correctness'] and d['bitwise_reference'] and d['max_diff']==0 and d['urma_rows_correct'] for r in records for d in r['diagnostics'])
        report['diagnostics']=[dict(mode=mode,verified_ranks=64,correctness=True,bitwise_reference=True,max_diff=0,urma_rows_correct=True,interference_detected=interference_detected) for mode in ['plain','aligned','pmu_aligned']]
        report['completed_sessions'].append(session)
        save('DIAGNOSTIC_COMPLETE')
        break
    report['npu_window_seconds']=round(time.monotonic()-window_start,2)
    save(report['state'])
    time.sleep(60)
print(json.dumps(report,separators=(',',':')))
'''


def runtime_source(here):
    code=(here/'runtime.py').read_text()
    marker='        cases = [(name, bs) for name, _, sizes in matrix(session) for bs in sizes]'
    assert code.count(marker)==1
    return (code.split(marker,1)[0]+TAIL).replace('timeout=min(500, remaining)','timeout=min(300, remaining)')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args=json.loads(Path(parser.parse_args().args_file).read_text())
    root=Path.cwd();here=Path(__file__).resolve().parent
    assert not (root/'combine-slice-native-probe-report.json').exists(),'PROBE_ALREADY_ATTEMPTED'
    execution=root/'runs/combine-slice-run/8/execution'
    assert json.loads((execution/'script-source.json').read_text())['commit']=='c4f58ad3b02d2c5c37b08288d00cf67336ac7158'
    assert json.loads((execution/'execution.json').read_text())['status']=='EXITED'
    prior=json.loads((root/'combine-slice-full.json').read_text())
    assert len(prior['last_attempt']['workers'][-1]['nodes'])==8 and all(n['owned_remaining']==0 for n in prior['last_attempt']['workers'][-1]['nodes'])
    sys.path.insert(0,str(here));spec=importlib.util.spec_from_file_location('slice_probe_runner',here/'run.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    packages=json.loads((here/'packages.json').read_text());worker=(here/'probe_worker.py').read_text()
    prepared=m.invoke(args,'PACKAGES='+repr(packages)+'\nWORKER='+repr(worker)+'\nCPU='+repr(PREPARE_CPU)+'\n'+PREPARE_REMOTE,70)
    assert prepared['ready'];(root/'combine-slice-native-probe-prepared.json').write_text(json.dumps(prepared))
    engine=m.load('slice_probe_engine',here.parent/'hybrid_bench/run.py');policy=m.load('slice_probe_policy',here/'monitor_policy.py')
    supervisor=engine.SUPERVISOR.replace("str(root/'worker.py')","str(root/'worker_probe.py')").replace("str(root/'jit'/CFG['label'])","str(root/'jit'/CFG['kind'])")
    supervisor=supervisor.replace("env.update(CFG.get('experiment_env',{}))","env.update(CFG.get('experiment_env',{}))\nenv.update(TMPDIR=str(root/'tmp'),TMP=str(root/'tmp'),TEMP=str(root/'tmp'))")
    supervisor=supervisor.replace('if owned():cleanup()','for _ in range(3):\n  if not owned():break\n  cleanup()')
    run='combine-slice-e5b6781b-20261215-native-probe-a1'
    code='RUN_ID='+repr(run)+'\nATTEMPT=1\nWAIT_BUDGET=1800\nSESSIONS='+repr(['candidate'])+'\nPORT_BASE=59400\nCARRY_SOURCE=None\nPLAN_SOURCE='+repr((here/'plan.py').read_text())+'\nNPU_SOURCE='+repr(engine.NPU_SOURCE)+'\nSUPERVISOR='+repr(supervisor)+'\nHOST='+repr(policy.record_only_host(engine.HOST))+'\nCOLLECT='+repr(engine.COLLECT)+'\n'+runtime_source(here)
    (root/'combine-slice-native-probe-active.json').write_text(json.dumps(dict(run_id=run,diagnostic_only=True,bs=32,modes=['plain','aligned','pmu_aligned'])))
    report=m.invoke(args,code,2200,run)
    (root/'combine-slice-native-probe-report.json').write_text(json.dumps(report))
    for w in report['workers']:
        for n in w['nodes']:
            n['interference_event_count']=len(n.pop('interference_events',[]));n.pop('log',None)
    encoded=json.dumps(report,separators=(',',':'));assert len(encoded.encode())<15000;print(encoded)
    assert report['state']=='DIAGNOSTIC_COMPLETE','NATIVE_PROBE_NOT_COMPLETE'


if __name__=='__main__':main()
