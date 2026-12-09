"""更新获准的本测试控制脚本，核对旧版本及清理状态后开始短时运行。"""
import argparse
import hashlib
import json
from pathlib import Path
from pod_transport import PodTransport
from pod_short_window_run import main as monitor

REMOTE=r"""
import concurrent.futures,hashlib,json,pathlib,sys,time
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5');state=root/'state'
assert not (state/'nightly-suite.active.json').exists(),'ACTIVE_CONTROLLER'
assert not (root/'short-watch/active.lock').exists(),'ACTIVE_WATCHER'
assert not (root/'NEEDS_SYNC.json').exists(),'INCOMPLETE_DEPLOYMENT'
cfg=json.loads((root/'cluster.json').read_text())
assert cfg['deployment_id']==EXPECTED_DEPLOYMENT,'UNEXPECTED_DEPLOYMENT'
ready=state/('dispatch-nightly-ready-'+cfg['revision'][:12]);current=ready/'current-run.json'
assert json.loads(current.read_text())['run_id']==PREVIOUS_RUN
child=json.loads((state/('dispatch-nightly-'+PREVIOUS_RUN+'-d')/'summary.json').read_text())
assert len(child['cleanup'])==8 and all(r['status']=='PASS' and r['owned_remaining']==0 for r in child['cleanup'])
sys.path.insert(0,str(root/'controller'))
from cluster_handoff import Cluster
cluster=Cluster(root)
def update(node):
 body=r'''import hashlib,json,pathlib
root=pathlib.Path(ROOT)
assert not (root/'state/nightly-suite.active.json').exists()
for name,content in FILES.items():
 p=root/'controller'/name
 assert hashlib.sha256(p.read_bytes()).hexdigest()==PREVIOUS_HASHES[name],'CONTROLLER_CHANGED'
 backup=root/(UPDATE_NAME+'-before-'+name)
 assert not backup.exists(),'READ_PREVIOUS_UPDATE_BEFORE_REPLAY'
 backup.write_bytes(p.read_bytes());p.write_text(content)
 assert hashlib.sha256(p.read_bytes()).hexdigest()==hashlib.sha256(content.encode()).hexdigest()
print(json.dumps({'node':NODE,'status':'PASS','npu_test_run':False}))
'''
 fields=dict(ROOT=str(root),NODE=node,FILES=FILES,PREVIOUS_HASHES=PREVIOUS_HASHES,UPDATE_NAME=UPDATE_NAME)
 return cluster.transport.call(node,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+body,30,'update-evidence')
(root/'NEEDS_SYNC.json').write_text(json.dumps({'reason':'OCCUPANCY_EVIDENCE_UPDATE'}))
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(update,range(8)))
assert all(r.get('status')=='PASS' and r.get('transport_exit')==0 for r in rows),'UPDATE_INCOMPLETE'
cluster.refresh_deployment()
check=cluster.check();assert check['status']=='PASS'
current.rename(ready/('current-run.before-'+UPDATE_NAME+'.json'))
(root/'NEEDS_SYNC.json').unlink()
report={'node':0,'status':'PASS','deployment_id':cluster.config['deployment_id'],'nodes':rows,'check':check,'npu_test_run':False,
        'previous_run':PREVIOUS_RUN,'previous_results_preserved':True,'previous_passes_not_carried_to_new_deployment':child['cases_passed']}
(root/(UPDATE_NAME+'-update.json')).write_text(json.dumps(report,indent=2))
print(json.dumps(report))
"""

def main(args):
    work=Path.cwd()/'occupancy-evidence-update';transport=PodTransport(args,work)
    name=args.get('update_name','occupancy-evidence')
    assert __import__('re').fullmatch('[a-z0-9-]{1,40}',name)
    files={n:Path(__file__).with_name(n).read_text() for n in args['previous_hashes']}
    assert set(files)<=set(('remote_dispatch_control.py','pod_run_dispatch_nightly.py'))
    fields=dict(FILES=files,PREVIOUS_HASHES=args['previous_hashes'],UPDATE_NAME=name,
                EXPECTED_DEPLOYMENT=args['expected_deployment'],PREVIOUS_RUN=args['previous_run'])
    result=transport.call(0,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+REMOTE,240,'update')
    (work/'summary.json').write_text(json.dumps(result,indent=2))
    if result.get('status')!='PASS' or result.get('transport_exit')!=0:
        print(json.dumps(result));return 2
    return monitor(args)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
