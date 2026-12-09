"""复用单例已验证的MEM32二进制，从零分批重测312项Dispatch并独立保存结果。"""
import argparse
import json
from pathlib import Path
from pod_transport import PodTransport


def batch_controller(text):
    changes={
        'assert 120<=seconds<=270 and cooldown>=60':'assert 120<=seconds<=570 and cooldown>=60',
        'assert 1<=size<=36':'assert 1<=size<=108',
    }
    for old,new in changes.items():
        assert text.count(old)==1,'CONTROLLER_LAYOUT_CHANGED'
        text=text.replace(old,new)
    compile(text,'mem32-bulk-controller','exec')
    return text


REMOTE=r'''
import concurrent.futures,contextlib,hashlib,json,os,pathlib,sys,time,uuid
base=pathlib.Path('/opt/tilexr-comm-nightly-86d5');canary=base/'mem32-canary';home=base/'mem32-bulk'
root=canary/'suites/589a3af5ca92';state=home/'state'
assert not (base/'state/nightly-suite.active.json').exists(),'BASE_CONTROLLER_ACTIVE'
assert not (base/'short-watch/active.lock').exists(),'BASE_WATCHER_ACTIVE'
passed=json.loads((canary/'canary-run.json').read_text())
assert passed['status']=='PASS' and passed['cases_passed']==1 and passed['cleanup_confirmed'],'CANARY_NOT_VALIDATED'
assert passed['deployment_id']=='483c687c86140c85a23f2f582ae83edc68271bb2ddde06485924021ae3ddcdf4'
assert not list((canary/'state').glob('dispatch-nightly-*/active.lock')),'CANARY_STILL_RUNNING'
assert not home.exists(),'READ_PREVIOUS_BULK_STATE_BEFORE_REPLAY'
for name in ('controller','state','logs'): (home/name).mkdir(parents=True,exist_ok=True)
for name,text in FILES.items():
 assert pathlib.Path(name).name==name
 (home/'controller'/name).write_text(text)
cfg=json.loads((canary/'cluster.json').read_text());cfg.pop('selected_case_names',None)
sys.path.insert(0,str(home/'controller'))
from pod_transport import PodTransport
transport=PodTransport(cfg,home/'transport')
prepared=json.loads((canary/'prepare.json').read_text())
artifacts=prepared['artifacts']
binary=next(item for item in artifacts if item['name']=='urma_bench')
alias=dict(binary,name='python3');artifacts=artifacts+[alias]
def verify(node):
 code=r"""import hashlib,json,os,pathlib
root=pathlib.Path(ROOT)
for item in ARTIFACTS:
 if item['name']=='python3':continue
 assert hashlib.sha256((root/'build/urma_sgl'/item['name']).read_bytes()).hexdigest()==item['sha256'],'VALIDATED_BINARY_CHANGED'
for name,expected in OVERLAY.items():
 assert hashlib.sha256((root/'source/tools/urma_coalesce_bench'/name).read_bytes()).hexdigest()==expected,'VALIDATED_SOURCE_CHANGED'
for item in SDK:
 assert hashlib.sha256((root/item['path']).read_bytes()).hexdigest()==item['sha256'],'SDK_CHANGED'
target=root/'build/urma_sgl/python3'
if not target.exists():os.link(root/'build/urma_sgl/urma_bench',target)
assert target.is_file() and not target.is_symlink()
assert hashlib.sha256(target.read_bytes()).hexdigest()==ALIAS['sha256']
print(json.dumps(dict(node=NODE,status='PASS',npu_test_run=False,executable_name='python3')))
"""
 fields=dict(ROOT=str(root),NODE=node,ARTIFACTS=artifacts,OVERLAY=prepared['overlay_files_sha256'],SDK=prepared['sdk_artifacts'],ALIAS=alias)
 return transport.call(node,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+code,60,'verify-mem32-reuse')
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(verify,range(8)))
setup=dict(status='PREPARING',npu_test_run=False,nodes=nodes,expected_cases=312,mem_cases=204,executable_name='python3',fresh_measurements=True)
(home/'setup.json').write_text(json.dumps(setup,indent=2))
assert all(n.get('status')=='PASS' and n.get('transport_exit')==0 for n in nodes),'VALIDATED_ARTIFACT_CHECK_FAILED'
controls={name:hashlib.sha256(text.encode()).hexdigest() for name,text in FILES.items()}
identity=dict(baseline_revision=cfg['revision'],source_tree_sha256=prepared['source_tree_sha256'],
              overlay_files_sha256=prepared['overlay_files_sha256'],artifacts=artifacts,
              sdk_artifacts=prepared['sdk_artifacts'],controller_sha256=controls,expected_cases=312,
              batch_window_seconds=570,hard_release_target_seconds=600,cooldown_seconds=60,batch_size=108)
deployment=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
cfg.update(deployment_id=deployment,controller_revision=CONTROL_REVISION,batch_size=108,batch_window_seconds=570,cooldown_seconds=60,retry_failed=0)
cfg['sdk_artifacts']={'dispatch':prepared['sdk_artifacts']}
(home/'cluster.json').write_text(json.dumps(cfg,indent=2))
(home/'MANIFEST.json').write_text(json.dumps(dict(identity,deployment_id=deployment,canary_deployment_id=passed['deployment_id']),indent=2))
stage=state/('basic-cluster-stage-'+cfg['revision'][:12]);stage.mkdir()
(stage/'summary.json').write_text(json.dumps(dict(status='PASS',revision=cfg['revision'],runtime='host',nodes=[dict(node=n,artifacts=artifacts) for n in range(8)]),indent=2))
run='pod94-mem32-bulk-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+uuid.uuid4().hex[:6]
settings=dict(cfg,suite='dispatch',run_id=run,start=True,max_wall_seconds=1800,case_timeout_seconds=120)
assert 'resume_run_id' not in settings,'FRESH_RUN_REQUIRED'
reference=dict(status='LAUNCHING',run_id=run,deployment_id=deployment,expected_cases=312,executable_name='python3',fresh_measurements=True)
(home/'latest.json').write_text(json.dumps(reference,indent=2))
from pod_run_grouped_nightly import main as execute
previous=pathlib.Path.cwd();os.chdir(state)
try:
 with (home/'logs'/('run-'+run+'.log')).open('w') as log,contextlib.redirect_stdout(log):code=execute(settings)
finally:os.chdir(previous)
data=json.loads((state/('dispatch-nightly-'+run)/'summary.json').read_text());clean=data.get('cleanup',[])
result={k:data.get(k) for k in ('run_id','status','reason','cases_passed','cases_failed','cases_pending','expected_cases','npu_test_run')}
result.update(deployment_id=deployment,implementation='mem32-ring8',mem_workers=32,ub_slots=8,executable_name='python3',
 fresh_measurements=True,old_results_carried=0,batch_window_seconds=570,cooldown_seconds=60,
 cleanup_confirmed=len(clean)==8 and all(n.get('status')=='PASS' and n.get('owned_remaining')==0 for n in clean),
 results_directory=str(state/('dispatch-nightly-'+run)))
phases={}
for item in data.get('cases',{}).values():
 counts=phases.setdefault(item['phase'],dict(passed=0,failed=0,pending=0))
 counts['passed' if item['status']=='PASS' else 'failed' if item['status']=='FAIL' else 'pending']+=1
result['phases']=phases
result['batches']=[dict(execution=b.get('execution'),cases=len(b.get('cases',[])),complete_cases=b.get('complete_cases'),npu_window_seconds=b.get('npu_window_seconds'),collection_seconds=b.get('collection_seconds')) for b in data.get('attempts',[])]
(home/'latest.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
raise SystemExit(0 if code==0 and result['cleanup_confirmed'] and result['cases_passed']==312 else 2)
'''

INSPECT=r'''
import json,pathlib
home=pathlib.Path('/opt/tilexr-comm-nightly-86d5/mem32-bulk');report=dict(scope='saved MEM32 bulk evidence only',npu_test_run=False)
for name in ('setup.json','latest.json'):
 p=home/name
 if p.is_file():report[name]=json.loads(p.read_text())
if (home/'latest.json').is_file():
 run=json.loads((home/'latest.json').read_text())['run_id']
 p=home/'state'/('dispatch-nightly-'+run)/'summary.json'
 if p.is_file():
  data=json.loads(p.read_text());report['progress']={k:data.get(k) for k in ('status','reason','cases_passed','cases_failed','cases_pending','npu_may_be_active','cleanup')}
  report['attempts']=[dict(execution=b.get('execution'),complete_cases=b.get('complete_cases'),nodes=[{k:n.get(k) for k in ('node','status','reason','error_type','current_case','occupancy_at_stop')} for n in b.get('nodes',[])],harvest=[dict(node=n.get('node'),status=n.get('status'),passed=len(n.get('passed_cases',[])),failed=len(n.get('failed_cases',[])),errors=n.get('errors',[])[:4]) for n in b.get('harvest',[])]) for b in data.get('attempts',[])[-1:]]
 for p in (home/'logs').glob('*.log'):
  report[p.name]=[s[:250] for s in p.read_text(errors='replace').splitlines() if any(v in s for v in ('Error','Traceback','AssertionError'))][-8:]
print(json.dumps(report))
'''


def main(args):
    work=Path.cwd()/'mem32-bulk';work.mkdir(exist_ok=True);transport=PodTransport(args,work)
    if args.get('inspect'):
        row=transport.call(0,INSPECT,60,'read-bulk-evidence');print(json.dumps(row));return 0
    names=('pod_transport.py','native_ssh_probe.py','pod_ssh_auth.py','nightly_records.py',
           'remote_dispatch_control.py','pod_run_grouped_nightly.py')
    files={n:Path(__file__).with_name(n).read_text() for n in names}
    files['pod_run_grouped_nightly.py']=batch_controller(files['pod_run_grouped_nightly.py'])
    old="code=bench.run_dispatch_batches(args,matrix,(args.build/'urma_bench').resolve(),"
    new="code=bench.run_dispatch_batches(args,matrix,(args.build/'python3').resolve(),"
    assert files['remote_dispatch_control.py'].count(old)==1
    files['remote_dispatch_control.py']=files['remote_dispatch_control.py'].replace(old,new)
    assert __import__('re').fullmatch('[0-9a-f]{40}',args['controller_revision'])
    row=transport.call(0,'FILES='+repr(files)+'\nCONTROL_REVISION='+repr(args['controller_revision'])+'\n'+REMOTE,1990,'run-mem32-bulk')
    (work/'summary.json').write_text(json.dumps(row,indent=2))
    print(json.dumps(row))
    return 0 if row.get('status')=='PASS' and row.get('cases_passed')==312 and row.get('cleanup_confirmed') else 2


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
