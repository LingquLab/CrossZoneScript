"""在已准备的机器端按5分钟批次和1分钟让出资源规则插空运行；不重复构建。"""
import argparse
import json
from pathlib import Path
from pod_transport import PodTransport

REMOTE=r'''
import json,pathlib,re,subprocess,sys,time,uuid
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5');state=root/'state'
assert not (root/'NEEDS_SYNC.json').exists(),'INCOMPLETE_DEPLOYMENT'
assert not (state/'nightly-suite.active.json').exists(),'ANOTHER_CONTROLLER_RUNNING'
assert not (root/'short-watch/active.lock').exists(),'OLD_WATCHER_STILL_RUNNING'
cfg=json.loads((root/'cluster.json').read_text());assert cfg.get('batch_mode') is True
assert cfg['batch_window_seconds']==270 and cfg['cooldown_seconds']==60
ready=state/('dispatch-nightly-ready-'+cfg['revision'][:12])
current=ready/'current-run.json';previous=None
if current.is_file():
 previous=json.loads(current.read_text())['run_id'];assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',previous)
 p=state/('all-nightly-'+previous)/'summary.json';old=json.loads(p.read_text())
 assert old['deployment_id']==cfg['deployment_id'],'RESUME_DEPLOYMENT_CHANGED'
 assert old['status'] in ('INCOMPLETE','PASS','FAIL'),'PREVIOUS_COMMON_FAILURE_REQUIRES_INSPECTION'
 if old.get('cases_pending')==0 and old['status'] in ('PASS','FAIL') and len(old.get('suites',[]))==2:
  print(json.dumps({'node':0,'status':'MATRIX_COMPLETED','progress':old}));raise SystemExit(0)
run='pod94-batch-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+uuid.uuid4().hex[:6]
settings=dict(cfg,run_id=run,start=True,max_wall_seconds=MONITOR_SECONDS)
if previous:settings['resume_run_id']=previous
work=root/'batch-watch';work.mkdir(exist_ok=True)
config=work/(run+'.json');config.write_text(json.dumps(settings,indent=2))
p=current.with_suffix('.tmp');p.write_text(json.dumps({'run_id':run}));p.replace(current)
with (work/(run+'.log')).open('w') as log:
 process=subprocess.run([sys.executable,str(root/'controller/pod_run_all_nightly.py'),'--args-file',str(config)],cwd=state,stdout=log,stderr=subprocess.STDOUT,timeout=MONITOR_SECONDS+180)
summary=json.loads((state/('all-nightly-'+run)/'summary.json').read_text())
clean=not (state/'nightly-suite.active.json').exists()
for suffix in ('-d','-b'):
 p=state/('dispatch-nightly-'+run+suffix)/'summary.json'
 if p.is_file():
  child=json.loads(p.read_text());clean &= len(child.get('cleanup',[]))==8 and all(n.get('status')=='PASS' and n.get('owned_remaining')==0 for n in child['cleanup'])
report={k:summary.get(k) for k in ('run_id','status','reason','deployment_id','cases_passed','cases_failed','cases_pending','npu_test_run','suites')}
report.update(node=0,cleanup_confirmed=clean,results_directory=str(state/('all-nightly-'+run)),batch_window_seconds=270,cooldown_seconds=60)
(work/'latest.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
'''

def main(args):
    work=Path.cwd()/'five-minute-batch-run';transport=PodTransport(args,work)
    seconds=args.get('monitor_seconds',900);assert 600<=seconds<=28800
    result=transport.call(0,'MONITOR_SECONDS='+repr(seconds)+'\n'+REMOTE,seconds+240,'batch-run')
    (work/'summary.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
    safe=result.get('cleanup_confirmed',result.get('status')=='MATRIX_COMPLETED')
    return 0 if result.get('status') in ('INCOMPLETE','PASS','FAIL','MATRIX_COMPLETED') and safe and result.get('transport_exit')==0 else 2

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
