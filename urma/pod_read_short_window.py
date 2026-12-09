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
    row['failed']=[dict(name=n,**{k:c.get(k) for k in ('status','reason','errors','logs')}) for n,c in data.get('cases',{}).items() if c['status'] in ('FAIL','BLOCKED')][:2]
    children.append(row)
  report['children']=children
print(json.dumps(report))
'''


def main(args):
    work=Path.cwd()/'short-window-session';report={'scope':'saved evidence plus read-only seed state; no replay'}
    p=work/'summary.json'
    if p.is_file():report['saved']=json.loads(p.read_text())
    log=work/'0-short-window.log'
    if log.is_file():
        lines=log.read_text(errors='replace').splitlines()
        report['saved_error_excerpt']=[line[:220] for line in lines if re.search(r'Error:|Exception:|Traceback|AssertionError',line)][:8]
    transport=PodTransport(args,work)
    report['current']=transport.call(0,REMOTE,45,'read-status')
    print(json.dumps(report))
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
