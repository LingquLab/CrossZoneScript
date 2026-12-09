"""把5分钟批量调度安装到测试目录，核对旧版本和清理状态后进行短时验证。"""
import argparse
import json
from pathlib import Path
from pod_transport import PodTransport
from pod_run_prepared_batches import main as run_prepared

REMOTE=r"""
import concurrent.futures,hashlib,json,pathlib,sys
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5');state=root/'state'
assert not (state/'nightly-suite.active.json').exists(),'ACTIVE_CONTROLLER'
assert not (root/'short-watch/active.lock').exists(),'ACTIVE_OLD_WATCHER'
assert not (root/'NEEDS_SYNC.json').exists(),'INCOMPLETE_DEPLOYMENT'
backup=root/'batch5-backup';backup.mkdir(exist_ok=True)
assert not (backup/'summary.json').exists(),'READ_PREVIOUS_INSTALL_BEFORE_REPLAY'
report={'node':0,'status':'RUNNING','npu_test_run':False}
def save():(backup/'summary.json').write_text(json.dumps(report,indent=2))
sys.path.insert(0,str(root/'controller'))
from pod_transport import PodTransport
cfg=json.loads((root/'cluster.json').read_text());transport=PodTransport(cfg,backup/'transport')
marker=root/'NEEDS_SYNC.json'
try:
 marker.write_text(json.dumps({'reason':'FIVE_MINUTE_BATCH_INSTALL'}));save()
 def install(node):
  body=r'''import hashlib,json,pathlib
root=pathlib.Path(ROOT);backup=root/'batch5-backup';backup.mkdir(exist_ok=True)
assert not (root/'state/nightly-suite.active.json').exists()
for name,content in FILES.items():
 p=root/'controller'/name
 if name in PREVIOUS:
  assert p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==PREVIOUS[name],'CONTROLLER_CHANGED: '+name
  target=backup/name;assert not target.exists(),'UPDATE_ALREADY_ATTEMPTED'
  target.write_bytes(p.read_bytes())
 else:assert not p.exists(),'UNEXPECTED_EXISTING_MODULE: '+name
 p.write_text(content)
 assert hashlib.sha256(p.read_bytes()).hexdigest()==hashlib.sha256(content.encode()).hexdigest()
for name,content in DOCS.items():(root/name).write_text(content)
print(json.dumps({'node':NODE,'status':'PASS','npu_test_run':False}))
'''
  fields=dict(ROOT=str(root),FILES=FILES,PREVIOUS=PREVIOUS,DOCS=DOCS,NODE=node)
  return transport.call(node,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+body,45,'install')
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:report['nodes']=list(pool.map(install,range(8)))
 assert all(n.get('status')=='PASS' and n.get('transport_exit')==0 for n in report['nodes']),'BATCH_INSTALL_INCOMPLETE'
 from cluster_handoff import Cluster
 cluster=Cluster(root);cluster.config.update(batch_mode=True,batch_size=36,batch_window_seconds=270,cooldown_seconds=60,controller_revision=CONTROLLER_REVISION)
 cluster.refresh_deployment();report['deployment_id']=cluster.config['deployment_id']
 report['check']=cluster.check();assert report['check']['status']=='PASS','BATCH_PREFLIGHT_FAILED'
 current=cluster.ready/'current-run.json'
 if current.is_file():
  previous=json.loads(current.read_text())['run_id']
  report['previous_run_preserved']=previous
  current.rename(backup/'previous-current-run.json')
 marker.unlink();report['status']='BATCHES_PREPARED'
except Exception as exc:report.update(status='FAIL',reason=type(exc).__name__+':'+str(exc)[:200])
finally:save()
print(json.dumps(report))
"""


def main(args):
    work=Path.cwd()/'five-minute-batch-install';transport=PodTransport(args,work)
    names=('remote_dispatch_control.py','pod_run_dispatch_nightly.py','pod_run_all_nightly.py','cluster_handoff.py','nightly_status.py','nightly_records.py','pod_run_grouped_nightly.py')
    files={n:Path(__file__).with_name(n).read_text() for n in names}
    docs={n:Path(__file__).with_name(n).read_text() for n in ('HANDOFF.md','AI_GUIDE.md','BATCH_EXECUTION.md')}
    fields=dict(FILES=files,DOCS=docs,PREVIOUS=args['previous_hashes'],CONTROLLER_REVISION=args['controller_revision'])
    result=transport.call(0,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+REMOTE,300,'install-batch5')
    (work/'summary.json').write_text(json.dumps(result,indent=2))
    if result.get('status')!='BATCHES_PREPARED' or result.get('transport_exit')!=0:
        print(json.dumps(result));return 2
    if args.get('start') is True:return run_prepared(args)
    print(json.dumps(result));return 0

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
