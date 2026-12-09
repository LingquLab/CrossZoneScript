"""请求本任务监控与用例调度停止，并确认已有清理记录。"""
import argparse
import json
from pathlib import Path
from pod_transport import PodTransport

REMOTE=r'''
import json,pathlib,re,time
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5');watch=root/'short-watch';state=root/'state'
if watch.is_dir():(watch/'stop.requested').touch()
cfg=json.loads((root/'cluster.json').read_text());ready=state/('dispatch-nightly-ready-'+cfg['revision'][:12])
current=ready/'current-run.json'
if current.is_file():
 run=json.loads(current.read_text())['run_id'];assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',run)
 for name in ('all-nightly-'+run,'dispatch-nightly-'+run+'-d','dispatch-nightly-'+run+'-b'):
  directory=state/name
  if directory.is_dir():(directory/'stop.requested').touch()
end=time.monotonic()+330
while ((watch/'active.lock').exists() or (state/'nightly-suite.active.json').exists()) and time.monotonic()<end:time.sleep(2)
report={'node':0,'status':'STOP_NOT_CONFIRMED','watcher_active':(watch/'active.lock').exists(),'controller_active':(state/'nightly-suite.active.json').exists()}
if current.is_file():
 run=json.loads(current.read_text())['run_id'];assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',run)
 report['run_id']=run;clean=[]
 for suffix in ('-d','-b'):
  p=state/('dispatch-nightly-'+run+suffix)/'summary.json'
  if p.is_file():
   data=json.loads(p.read_text());ok=len(data.get('cleanup',[]))==8 and all(n.get('status')=='PASS' and n.get('owned_remaining')==0 for n in data['cleanup'])
   clean.append(ok);report[suffix]={k:data.get(k) for k in ('status','reason','cases_passed','cases_failed','cases_pending')}
 report['cleanup_confirmed']=bool(clean) and all(clean)
else:report['cleanup_confirmed']=not report['controller_active']
if not report['watcher_active'] and not report['controller_active'] and report['cleanup_confirmed']:report['status']='PAUSED_CLEAN'
print(json.dumps(report))
'''

def main(args):
    work=Path.cwd()/'pause-old-short-watch';transport=PodTransport(args,work)
    report=transport.call(0,REMOTE,350,'pause')
    (work/'summary.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
    return 0 if report.get('status')=='PAUSED_CLEAN' and report.get('transport_exit')==0 else 2

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
