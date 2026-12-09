"""读取短时运行保存记录和主节点状态；不重放测试或修改远端文件。"""
import argparse
import json
from pathlib import Path
import re

from pod_transport import PodTransport

REMOTE=r'''
import json,pathlib,os
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5')
report={'node':0,'scope':'read-only watcher/checkpoint and process-existence query'}
for label,path in [('watch',root/'short-watch/heartbeat.json'),('watch_lock',root/'short-watch/active.lock'),('controller_lock',root/'state/nightly-suite.active.json')]:
 if not path.is_file():report[label]={'present':False};continue
 data=json.loads(path.read_text());report[label]=data
 if label.endswith('lock'):report[label]['pid_exists']=pathlib.Path('/proc',str(data.get('pid',0))).exists()
cfg=json.loads((root/'cluster.json').read_text());ready=root/'state'/('dispatch-nightly-ready-'+cfg['revision'][:12])
current=ready/'current-run.json'
if current.is_file():
 run=json.loads(current.read_text())['run_id']
 import re
 assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',run)
 path=root/'state'/('all-nightly-'+run)/'summary.json'
 if path.is_file():
  data=json.loads(path.read_text());report['run']={k:data.get(k) for k in ('run_id','status','reason','npu_test_run','cases_passed','cases_failed','cases_pending','suites','active_run_id')}
  children=[]
  for suffix in ('-d','-b'):
   child=root/'state'/('dispatch-nightly-'+run+suffix)/'summary.json'
   if child.is_file():
    data=json.loads(child.read_text());row={k:data.get(k) for k in ('run_id','status','reason','npu_test_run','cases_passed','cases_failed','cases_pending','cleanup')}
    row['preflight']=[{k:r.get(k) for k in ('node','status','reason','error_type','transport_exit','nightly_cases')} for r in data.get('preflight',[])]
    row['failed']=[dict(name=n,**{k:c.get(k) for k in ('status','reason')}) for n,c in data.get('cases',{}).items() if c['status'] in ('FAIL','BLOCKED')][:2]
    row['attempts']=[dict(execution=a.get('execution'),nodes=[{k:n.get(k) for k in ('node','status','reason','error_type','transport_exit','common_environment_error','errors','owned_remaining','output','occupancy_at_stop')} for n in a.get('nodes',[])]) for a in data.get('attempts',[])][-1:]
    children.append(row)
  report['children']=children
if DETAILS and report.get('children'):
 import sys,concurrent.futures
 sys.path.insert(0,str(root/'controller'))
 from pod_transport import PodTransport
 transport=PodTransport(cfg,root/'short-watch/transport')
 child=report['children'][0];attempts=child.get('attempts',[])
 if attempts:
  attempt=attempts[-1]['execution'];run=child['run_id']
  def read_node(node):
   source="""import pathlib,json,re
root=pathlib.Path(ROOT);base=pathlib.Path('/tmp/tilexr-dispatch-watch-'+RUN)
paths=[base/(ATTEMPT+'.log'),base/'run-command.log',root/'results/watch'/RUN/ATTEMPT/'batches/qp8_8'/('rank'+str(NODE*8)+'.log')]
result=[]
for path in paths:
 row={'file':path.name,'exists':path.is_file()}
 if path.is_file():
  lines=path.read_text(errors='replace').splitlines()
  row.update(bytes=path.stat().st_size,errors=[line[:300] for line in lines if re.search(r'FAIL |Error:|error:|Traceback|failed|Failed|Aborted|terminate',line)][:6])
 result.append(row)
print(json.dumps({'node':NODE,'logs':result}))
"""
   fields=dict(ROOT=str(root/'suites'/cfg['revision'][:12]),RUN=run,ATTEMPT=attempt,NODE=node)
   return transport.call(node,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+source,25,'read-attempt')
  with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:report['saved_node_logs']=list(pool.map(read_node,range(8)))
print(json.dumps(report))
'''


def main(args):
    work=Path.cwd()/'short-window-session';report={'scope':'saved evidence plus read-only seed state; no replay'}
    p=work/'summary.json'
    if p.is_file():
        saved=json.loads(p.read_text());report['saved']={k:saved.get(k) for k in ('status','reason','windows','progress','cleanup_confirmed','npu_test_run')}
    update=Path.cwd()/'occupancy-evidence-update'
    if (update/'summary.json').is_file():
        saved=json.loads((update/'summary.json').read_text());report['evidence_update']={k:saved.get(k) for k in ('status','reason','deployment_id','transport_exit','nodes')}
    if (update/'0-update.log').is_file():
        lines=(update/'0-update.log').read_text(errors='replace').splitlines()
        report['update_error_excerpt']=[line[:220] for line in lines if re.search(r'Error:|Exception:|Traceback|AssertionError',line)][:8]
    log=work/'0-short-window.log'
    if log.is_file():
        lines=log.read_text(errors='replace').splitlines()
        report['saved_error_excerpt']=[line[:220] for line in lines if re.search(r'Error:|Exception:|Traceback|AssertionError',line)][:8]
    transport=PodTransport(args,work)
    report['current']=transport.call(0,'DETAILS='+repr(args.get('details',False))+'\n'+REMOTE,75,'read-status')
    print(json.dumps(report))
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
