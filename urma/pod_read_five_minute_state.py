"""读取5分钟批量部署、运行及清理证据，不重放安装或测试。"""
import argparse
import json
from pathlib import Path
import re
from pod_transport import PodTransport

REMOTE=r'''
import json,pathlib,re
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5');state=root/'state'
report={'node':0,'scope':'read-only batch deployment, checkpoints and saved logs'}
for label,path in [('control_update',root/'verified-owner-backup/summary.json'),('admission',root/'batch-watch/admission-latest.json'),('marker',root/'NEEDS_SYNC.json'),('active',state/'nightly-suite.active.json'),('latest',root/'batch-watch/latest.json')]:
 if path.is_file():
  data=json.loads(path.read_text());report[label]=data
  if label=='active':report[label]['pid_exists']=pathlib.Path('/proc',str(data.get('pid',0))).exists()
 else:report[label]={'present':False}
cfg=json.loads((root/'cluster.json').read_text());report['configuration']={k:cfg.get(k) for k in ('deployment_id','batch_mode','batch_window_seconds','batch_size','cooldown_seconds')}
current=state/('dispatch-nightly-ready-'+cfg['revision'][:12])/'current-run.json'
if current.is_file():
 run=json.loads(current.read_text())['run_id'];assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',run)
 directory=state/('all-nightly-'+run);path=directory/'summary.json'
 if path.is_file():
  data=json.loads(path.read_text());report['run']={k:data.get(k) for k in ('run_id','status','reason','cases_passed','cases_carried','cases_failed','cases_pending','npu_test_run','suites','active_run_id')}
 children=[]
 for suffix in ('-d','-b'):
  path=state/('dispatch-nightly-'+run+suffix)/'summary.json'
  if not path.is_file():continue
  data=json.loads(path.read_text());row={k:data.get(k) for k in ('run_id','status','reason','cases_passed','cases_carried','cases_failed','cases_pending','npu_test_run','npu_may_be_active','cleanup')}
  row['active_case_count']=len(data.get('active_cases',[]))
  row['phases']={}
  for case in data.get('cases',{}).values():
   phase=row['phases'].setdefault(case['phase'],{})
   phase[case['status']]=phase.get(case['status'],0)+1
  row['preflight']=[{k:n.get(k) for k in ('node','status','reason','error_type','transport_exit','nightly_cases')} for n in data.get('preflight',[]) if n.get('status')!='PASS']
  row['batches']=[]
  for batch in data.get('attempts',[])[-2:]:
   item={k:batch.get(k) for k in ('execution','complete_cases','npu_window_seconds','collection_seconds')}
   item['case_count']=len(batch.get('cases',[]))
   item['nodes']=[{k:n.get(k) for k in ('node','status','reason','error_type','transport_exit','owned_remaining','current_case','occupancy_at_stop')} for n in batch.get('nodes',[])]
   item['harvest']=[dict(node=n['node'],status=n.get('status'),reason=n.get('reason'),error_type=n.get('error_type'),manifest_count=len(n.get('cases',[])),passed_count=len(n.get('passed_cases',[])),failed_count=len(n.get('failed_cases',[])),errors=n.get('errors',[])[:4]) for n in batch.get('harvest',[])]
   row['batches'].append(item)
  children.append(row)
 report['children']=children
 for name in ('dispatch-console.log','burst-console.log'):
  p=directory/name
  if p.is_file():
   lines=p.read_text(errors='replace').splitlines();report[name]={'bytes':p.stat().st_size,'errors':[s[:260] for s in lines if re.search(r'Error:|Traceback|AssertionError',s)][:6]}
print(json.dumps(report))
'''

def main(args):
    base=Path.cwd();report={'scope':'saved batch evidence plus read-only seed state'}
    for name in ('verified-owner-update','five-minute-batch-run'):
        p=base/name/'summary.json'
        if p.is_file():report[name]=json.loads(p.read_text())
        log=base/name/('0-update-controls.log' if name=='verified-owner-update' else '0-batch-run.log')
        if log.is_file():
            lines=log.read_text(errors='replace').splitlines();report[name+'-errors']=[s[:240] for s in lines if re.search(r'Error:|Traceback|AssertionError',s)][:8]
    transport=PodTransport(args,base/'five-minute-batch-diagnostic')
    report['current']=transport.call(0,REMOTE,45,'state')
    print(json.dumps(report))
    return 0

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
