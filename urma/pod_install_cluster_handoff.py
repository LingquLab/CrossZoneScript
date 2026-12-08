"""把控制脚本、版本记录和人/AI说明交付到POD；机器端只做CPU自检，不启动测试。"""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path

from make_nightly_bundle import FILES
from native_ssh_probe import read_credentials
from pod_transport import PodTransport

ROOT='/opt/tilexr-comm-nightly-86d5'

REMOTE=r'''
import hashlib,json,pathlib,sys
root=pathlib.Path(ROOT);root.mkdir(exist_ok=True);control=root/'controller';control.mkdir(exist_ok=True)
assert not (root/'state/nightly-suite.active.json').exists(),'EXISTING_TASK_REQUIRES_STOP_OR_RECOVERY'
for name,text in FILES.items():
 assert pathlib.Path(name).name==name and name.endswith(('.py','.md','.json','.cmd'))
 (control/name).write_text(text)
for name,text in DOCS.items():(root/name).write_text(text)
(root/'NODE.json').write_text(json.dumps({'node':NODE}))
(root/'inventory.json').write_text(json.dumps(INVENTORY,indent=2))
for name,action in [('run.sh','run'),('status.sh','status'),('stop.sh','stop'),('check.sh','check'),('rebuild.sh','rebuild'),('deploy.sh','deploy')]:
 script=root/name
 script.write_text('#!/usr/bin/env bash\nset -euo pipefail\nroot="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"\nexec python3 "$root/controller/cluster_handoff.py" '+action+' "$@"\n')
 script.chmod(0o700)
checks={name:hashlib.sha256((control/name).read_bytes()).hexdigest() for name in FILES}
assert checks==EXPECTED_HASHES
(root/'CONTROLLER_SHA256.json').write_text(json.dumps(checks,indent=2))
report=dict(node=NODE,status='PASS',root=str(root),controller_files=len(checks),npu_test_run=False)
if NODE==0:
 auth=json.loads((root/'ssh/seed-auth.json').read_text());assert auth['all_connected'],'SEED_AUTH_NOT_READY'
 cfg=dict(host=INVENTORY['nodes'][0]['host'],inventory_file=str(root/'inventory.json'),identity_file=auth['identity_file'],
  known_hosts_file=str(root/'ssh/known_hosts'),runtime='host',root_prefix=str(root/'suites')+'/',revision=META['sources']['dispatch'],
  burst_revision=META['sources']['burst'],burst_adapter_sha256=META['adapter_sha256'],controller_revision=CONTROLLER_REVISION,
  case_timeout_seconds=120,retry_failed=1,max_wall_seconds=28800,start=True)
 (root/'cluster.json').write_text(json.dumps(cfg,indent=2))
 state=root/'state';state.mkdir(exist_ok=True)
 for suite,stage in META['stages'].items():
  directory=state/('basic-cluster-stage-'+META['sources'][suite][:12]);directory.mkdir(exist_ok=True)
  (directory/'summary.json').write_text(json.dumps(stage,indent=2))
 ready=state/('dispatch-nightly-ready-'+cfg['revision'][:12]);ready.mkdir(exist_ok=True);runner=ready/'runner';runner.mkdir(exist_ok=True)
 summary=META['ready'];summary['controller_revision']=CONTROLLER_REVISION
 hashes={}
 for name in summary['runner_sha256']:
  data=(control/name).read_bytes();(runner/name).write_bytes(data);hashes[name]=hashlib.sha256(data).hexdigest()
 summary.update(runner_sha256=hashes,starter=str(ready/'start-nightly.py'),command_file=str(root/'run.sh'),status_command=str(root/'status.sh'),task_name=None)
 (ready/'summary.json').write_text(json.dumps(summary,indent=2));(ready/'cases.json').write_text(json.dumps(META['cases'],indent=2))
 (ready/'start-args.json').write_text(json.dumps(cfg,indent=2))
 sys.path.insert(0,str(control))
 from nightly_launch_files import STARTER
 (ready/'start-nightly.py').write_text(STARTER)
 from cluster_handoff import Cluster
 cluster=Cluster(root);cluster.refresh_deployment()
 report['deployment']=json.loads((root/'DEPLOYMENT.json').read_text())
print(json.dumps(report))
'''


def main(args):
    state=Path.cwd()/'persistent-nightly320-state';revision=args['revision']
    ready=state/('dispatch-nightly-ready-'+revision[:12]);prepared=json.loads((ready/'summary.json').read_text())
    assert prepared['status']=='PREPARED_PAUSED' and prepared['expected_cases']==320 and not prepared['npu_test_run']
    work=Path.cwd()/'cluster-handoff-install';transport=PodTransport(args,work)
    nodes=[]
    for node,host in enumerate(transport.hosts):
        user,_,port,allowed=read_credentials(args['credential_file'],host);assert host in allowed
        nodes.append(dict(node=node,host=host,user=user,port=port))
    names=tuple(FILES)+('cluster_handoff.py',)
    content={name:Path(__file__).with_name(name).read_text() for name in names}
    hashes={name:hashlib.sha256(text.encode()).hexdigest() for name,text in content.items()}
    docs={name:Path(__file__).with_name(name).read_text() for name in ('HANDOFF.md','AI_GUIDE.md')}
    stages={suite:json.loads((state/('basic-cluster-stage-'+sha[:12])/'summary.json').read_text()) for suite,sha in prepared['sources'].items()}
    assert all(stage['status']=='PASS' and all(row.get('full_source') for row in stage['nodes']) for stage in stages.values())
    burst=json.loads((Path.cwd()/'persistent-nightly320-state'/('burst-nightly-ready-'+prepared['sources']['burst'][:12])/'summary.json').read_text())
    meta=dict(ready=prepared,stages=stages,sources=prepared['sources'],adapter_sha256=burst['adapter_sha256'],cases=json.loads((ready/'cases.json').read_text()))
    def install(node):
        fields=dict(ROOT=ROOT,NODE=node,FILES=content,DOCS=docs,EXPECTED_HASHES=hashes,META=meta,INVENTORY={'nodes':nodes},CONTROLLER_REVISION=args['controller_revision'])
        source='\n'.join(key+'='+repr(value) for key,value in fields.items())+'\n'+REMOTE
        return transport.call(node,source,120,'install-handoff')
    report=dict(status='FAIL',root=ROOT,npu_test_run=False,nodes=[])
    first=install(0);report['nodes'].append(first)
    if first.get('status')=='PASS':
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:report['nodes']+=list(pool.map(install,range(1,8)))
    if len(report['nodes'])==8 and all(row.get('status')=='PASS' for row in report['nodes']):
        check="""import json,pathlib,subprocess
root=pathlib.Path(ROOT)
assert not list((root/'state').glob('all-nightly-*')),'UNEXPECTED_TEST_RUN_BEFORE_HANDOFF_CHECK'
steps=[]
if EXERCISE_SYNC:
 for suite in ('dispatch','burst'):
  for action in ('rebuild','deploy'):
   p=subprocess.run(['python3',str(root/'controller/cluster_handoff.py'),action,suite],capture_output=True,text=True,timeout=300)
   (root/'logs').mkdir(exist_ok=True);(root/'logs'/('handoff-'+action+'-'+suite+'.log')).write_text(p.stdout+p.stderr)
   assert p.returncode==0,'OFFLINE_HANDOFF_STEP_FAILED: '+action+' '+suite
   steps.append({'suite':suite,'action':action,'status':json.loads(p.stdout)['status']})
p=subprocess.run(['python3',str(root/'controller/cluster_handoff.py'),'check'],capture_output=True,text=True,timeout=360)
(root/'logs').mkdir(exist_ok=True);(root/'logs/handoff-check.log').write_text(p.stdout+p.stderr)
r={'node':0,'status':'FAIL','check_exit':p.returncode,'npu_test_run':False,'offline_steps':steps}
if p.returncode==0:
 r['check']=json.loads(p.stdout);q=subprocess.run(['python3',str(root/'controller/cluster_handoff.py'),'status'],capture_output=True,text=True,timeout=15)
 assert q.returncode==0;r['progress']=json.loads(q.stdout);assert r['progress']['cases_passed']==0 and not r['progress']['npu_test_run'];r['status']='PASS'
 r['deployment_id']=json.loads((root/'DEPLOYMENT.json').read_text())['deployment_id']
print(json.dumps(r))
"""
        report['verification']=transport.call(0,'EXERCISE_SYNC='+repr(args.get('exercise_sync',True))+'\nROOT='+repr(ROOT)+'\n'+check,1650,'independent-handoff-check')
        if report['verification'].get('status')=='PASS':report['status']='DEPLOYED_PAUSED'
    (work/'summary.json').write_text(json.dumps(report,indent=2))
    output={key:report[key] for key in ('status','root','npu_test_run')}
    output['nodes']=[{key:row.get(key) for key in ('node','status','controller_files','reason')} for row in report['nodes']]
    if report.get('verification',{}).get('deployment_id'):output['deployment_id']=report['verification']['deployment_id']
    elif first.get('deployment'):output['deployment_id']=first['deployment']['deployment_id']
    if 'verification' in report:output['verification']=report['verification']
    print(json.dumps(output))
    return 0 if report['status']=='DEPLOYED_PAUSED' else 2


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
