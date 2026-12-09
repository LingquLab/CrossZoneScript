"""仅更新测试控制与说明，保留旧测量来源，CPU检查通过后可继续5分钟批次。"""
import argparse
import json
from pathlib import Path
from pod_transport import PodTransport
from pod_run_prepared_batches import main as run_prepared

REMOTE=r'''
import concurrent.futures,hashlib,json,pathlib,sys
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5');state=root/'state'
assert not (state/'nightly-suite.active.json').exists(),'ACTIVE_CONTROLLER'
assert not (root/'short-watch/active.lock').exists(),'ACTIVE_WATCHER'
assert not (root/'NEEDS_SYNC.json').exists(),'INCOMPLETE_DEPLOYMENT'
cfg=json.loads((root/'cluster.json').read_text())
assert cfg['deployment_id']==PREVIOUS_DEPLOYMENT,'UNEXPECTED_DEPLOYMENT'
ready=state/('dispatch-nightly-ready-'+cfg['revision'][:12])
current=ready/'current-run.json';previous=current.read_bytes()
run=json.loads(previous)['run_id']
assert run==PREVIOUS_RUN,'RUN_CHANGED_SINCE_INSPECTION'
old=json.loads((state/('dispatch-nightly-'+run+'-d')/'summary.json').read_text())
assert old['cases_passed']==144 and old['cases_failed']==0,'PROGRESS_CHANGED'
assert len(old.get('cleanup',[]))==8 and all(n.get('status')=='PASS' and n.get('owned_remaining')==0 for n in old['cleanup']),'PREVIOUS_CLEANUP_UNCONFIRMED'
backup=root/'verified-owner-backup';backup.mkdir(exist_ok=True)
assert not (backup/'summary.json').exists(),'CHECK_PREVIOUS_UPDATE_BEFORE_REPLAY'
report=dict(node=0,status='RUNNING',npu_test_run=False,previous_deployment_id=PREVIOUS_DEPLOYMENT,previous_run=run,previous_cases_passed=144)
def save():(backup/'summary.json').write_text(json.dumps(report,indent=2))
sys.path.insert(0,str(root/'controller'))
from pod_transport import PodTransport
transport=PodTransport(cfg,backup/'transport')
marker=root/'NEEDS_SYNC.json'
try:
 save();marker.write_text(json.dumps(dict(reason='VERIFIED_PROCESS_OWNERSHIP_CONTROL_UPDATE')))
 def install(node):
  body=r"""import hashlib,json,pathlib
root=pathlib.Path(ROOT);backup=root/'verified-owner-backup';backup.mkdir(exist_ok=True)
assert not (root/'state/nightly-suite.active.json').exists(),'ACTIVE_CONTROLLER'
for name,content in FILES.items():
 p=root/'controller'/name
 assert hashlib.sha256(p.read_bytes()).hexdigest()==PREVIOUS_HASHES[name],'CONTROLLER_CHANGED: '+name
 assert not (backup/name).exists(),'UPDATE_ALREADY_ATTEMPTED'
 (backup/name).write_bytes(p.read_bytes());p.write_text(content)
 assert hashlib.sha256(p.read_bytes()).hexdigest()==hashlib.sha256(content.encode()).hexdigest()
for name,content in DOCS.items():
 p=root/name
 if p.exists():(backup/name).write_bytes(p.read_bytes())
 p.write_text(content)
print(json.dumps(dict(node=NODE,status='PASS',npu_test_run=False)))
"""
  fields=dict(ROOT=str(root),FILES=FILES,PREVIOUS_HASHES=PREVIOUS_HASHES,DOCS=DOCS,NODE=node)
  return transport.call(node,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+body,45,'update-controls')
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:report['nodes']=list(pool.map(install,range(8)))
 assert all(n.get('status')=='PASS' and n.get('transport_exit')==0 for n in report['nodes']),'CONTROL_UPDATE_INCOMPLETE'
 from cluster_handoff import Cluster
 cluster=Cluster(root);cluster.config['controller_revision']=CONTROLLER_REVISION;cluster.refresh_deployment()
 from pod_run_grouped_nightly import validate_control_adoption
 validate_control_adoption(dict(cluster.config,adopt_control_deployment=PREVIOUS_DEPLOYMENT),PREVIOUS_DEPLOYMENT)
 report['deployment_id']=cluster.config['deployment_id']
 report['check']=cluster.check();assert report['check']['status']=='PASS','CPU_PREFLIGHT_FAILED'
 assert current.read_bytes()==previous,'CURRENT_RUN_REFERENCE_CHANGED'
 marker.unlink();report.update(status='CONTROL_UPDATED_PAUSED',sources_sdk_binaries_unchanged=True,previous_run_preserved=True)
except Exception as exc:report.update(status='FAIL',reason=type(exc).__name__+':'+str(exc)[:180])
finally:save()
print(json.dumps(report))
'''


def main(args):
    work=Path.cwd()/'verified-owner-update';transport=PodTransport(args,work)
    names=('remote_dispatch_control.py','pod_run_grouped_nightly.py','pod_run_all_nightly.py','nightly_records.py')
    files={name:Path(__file__).with_name(name).read_text() for name in names}
    docs={name:Path(__file__).with_name(name).read_text() for name in ('HANDOFF.md','AI_GUIDE.md','BATCH_EXECUTION.md')}
    fields=dict(FILES=files,DOCS=docs,PREVIOUS_HASHES=args['previous_hashes'],PREVIOUS_DEPLOYMENT=args['adopt_control_deployment'],PREVIOUS_RUN=args['previous_run'],CONTROLLER_REVISION=args['controller_revision'])
    result=transport.call(0,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+REMOTE,300,'update-controls')
    (work/'summary.json').write_text(json.dumps(result,indent=2))
    if result.get('status')!='CONTROL_UPDATED_PAUSED' or result.get('transport_exit')!=0:
        print(json.dumps(result));return 2
    if args.get('start') is True:return run_prepared(args)
    print(json.dumps(result));return 0


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
