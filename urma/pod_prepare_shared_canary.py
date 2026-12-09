"""准备独立共核单例，构建成功后监控64卡空闲，再执行一次40% MEM对照。"""
import argparse
import json
from pathlib import Path
import re

from pod_prepare_mem32_canary import single_case_controller
from pod_run_mem32_bulk import batch_controller
from pod_transport import PodTransport

CASE='ratio-dispatch-row10240-mesh_all_mixed40-clos_fullmesh-bs256-write-single-k1-db8-qp16_8-expert_peer-direct-sq0'

INSPECT=r'''
import json,pathlib
home=pathlib.Path('/opt/tilexr-comm-nightly-86d5/shared-core-canary')
report=dict(scope='saved shared-core evidence only',npu_test_run=False)
lock=home/'watch.lock'
if lock.is_file():
 pid=lock.read_text().strip();report['watch_lock']=dict(pid=pid,pid_exists=pid.isdigit() and pathlib.Path('/proc',pid).exists())
for name in ('prepare.json','admission.json','canary-run.json'):
 p=home/name
 if p.is_file():
  value=json.loads(p.read_text())
  if name=='prepare.json':
   value.pop('sdk_artifacts',None);value.pop('isolated_nodes',None)
   value['nodes']=[{k:n.get(k) for k in ('node','status','reason','error_type','nightly_cases')} for n in value.get('nodes',[])]
  report[name]=value
p=home/'canary-run.json'
if p.is_file():
 run=json.loads(p.read_text())['run_id'];p=home/'state'/('dispatch-nightly-'+run)/'summary.json'
 if p.is_file():
  data=json.loads(p.read_text());report['progress']={k:data.get(k) for k in ('status','reason','cases_passed','cases_failed','cases_pending','npu_may_be_active','cleanup')}
  report['attempts']=[dict(execution=b.get('execution'),nodes=[{k:n.get(k) for k in ('node','status','reason','error_type','current_case','occupancy_at_stop')} for n in b.get('nodes',[])],harvest=[dict(node=n.get('node'),status=n.get('status'),passed=len(n.get('passed_cases',[])),errors=n.get('errors',[])[:4]) for n in b.get('harvest',[])]) for b in data.get('attempts',[])[-1:]]
for name in ('build.log','canary.log'):
 p=home/'logs'/name
 if p.is_file():report[name]=[s[:260] for s in p.read_text(errors='replace').splitlines() if any(v in s for v in ('error:','Error','Traceback','AssertionError'))][-8:]
print(json.dumps(report))
'''


def main(args):
    work=Path.cwd()/'shared-core-canary';work.mkdir(exist_ok=True);transport=PodTransport(args,work)
    if args.get('inspect'):
        row=transport.call(0,INSPECT,60,'shared-read-evidence');print(json.dumps(row));return 0
    if args.get('watch_only'):
        row=transport.call(0,Path(__file__).with_name('shared_core_run_remote.py').read_text(),1850,'run-prepared-shared')
        (work/'run.json').write_text(json.dumps(row,indent=2));print(json.dumps(row))
        return 0 if row.get('status') in ('PASS','WAITING_IDLE_WINDOW_ENDED','STOP_REQUESTED') and row.get('transport_exit')==0 else 2
    assert re.fullmatch('[0-9a-f]{40}',args['controller_revision'])
    matrix=json.loads(Path(__file__).with_name('nightly_cases.json').read_text())['cases']
    selected=[c for c in matrix if c['name']==CASE]
    assert len(selected)==1 and selected[0]['phase']=='ratio' and selected[0]['world']==64
    names=('mem32_overlay.py','shared_core_overlay.py','pod_transport.py','native_ssh_probe.py','pod_ssh_auth.py',
           'nightly_records.py','remote_dispatch_control.py','pod_run_grouped_nightly.py')
    files={n:Path(__file__).with_name(n).read_text() for n in names}
    files['pod_run_grouped_nightly.py']=single_case_controller(batch_controller(files['pod_run_grouped_nightly.py']))
    old="code=bench.run_dispatch_batches(args,matrix,(args.build/'urma_bench').resolve(),"
    assert files['remote_dispatch_control.py'].count(old)==1
    files['remote_dispatch_control.py']=files['remote_dispatch_control.py'].replace(old,old.replace('urma_bench','python3'))
    cfg=dict(experiment='shared-core-canary',implementation='shared-urma-mem-ring8',overlay_module='shared_core_overlay',
             previous_deployment_id='56a19fce20ed877a8a634622a8aa596dd656e6f389404e34c77bee0f3a6a919c',
             selected_cases=[CASE],files=files,window_seconds=570,executable_name='python3',
             controller_revision=args['controller_revision'],
             baseline_summary='mem32-bulk/state/dispatch-nightly-pod94-mem32-bulk-20261209T111649Z-d73f95/summary.json')
    body=Path(__file__).with_name('mem32_prepare_remote.py').read_text()
    row=transport.call(0,'CONFIG='+repr(cfg)+'\n'+body,800,'prepare-shared')
    (work/'prepare.json').write_text(json.dumps(row,indent=2))
    if row.get('status')!='CANARY_PREPARED_PAUSED' or row.get('transport_exit')!=0:
        print(json.dumps(row));return 2
    if args.get('run_canary') is True:
        body=Path(__file__).with_name('shared_core_run_remote.py').read_text()
        row=transport.call(0,body,1850,'run-shared-canary')
        (work/'run.json').write_text(json.dumps(row,indent=2))
    print(json.dumps(row))
    return 0 if row.get('status') in ('CANARY_PREPARED_PAUSED','PASS','WAITING_IDLE_WINDOW_ENDED') and row.get('transport_exit')==0 else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
