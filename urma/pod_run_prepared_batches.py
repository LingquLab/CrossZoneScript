"""在已准备的机器端按5分钟批次和1分钟让出资源规则插空运行；不重复构建。"""
import argparse
import json
from pathlib import Path
from pod_transport import PodTransport

REMOTE=r'''
import calendar,json,pathlib,re,subprocess,sys,time,uuid
def confirmed_foreign_interruption(child,allow_unreadable=False):
 if child.get('reason')!='COMMON_ENVIRONMENT_FAILURE':return False
 clean=child.get('cleanup',[])
 if len(clean)!=8 or not all(n.get('status')=='PASS' and n.get('owned_remaining')==0 for n in clean):return False
 attempts=child.get('attempts',[])
 if not attempts:return False
 batch=attempts[-1];bad=[n for n in batch.get('nodes',[]) if n.get('status')!='PASS']
 if not bad:return False
 for node in bad:
  if allow_unreadable and node.get('status')=='BUSY':
   devices=node.get('devices',[])
   if node.get('npu_test_run') is not False or len(devices)!=8:return False
   if any(d.get('state') not in ('idle','busy') for d in devices) or not any(d.get('state')=='busy' for d in devices):return False
   continue
  if node.get('status')!='FAIL' or node.get('reason')!='FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY':return False
  devices=node.get('occupancy_at_stop',{}).get('devices',[])
  if len(devices)!=8 or any(d.get('state')=='unknown' for d in devices):return False
  identified=any(d.get('foreign',0)>0 and any(p.get('exists') and p.get('program') and not p.get('task_tag') and not p.get('test_path') for p in d.get('processes',[])) for d in devices)
  unreadable=allow_unreadable and any(d.get('foreign',0)>0 and any(p.get('exists') and p.get('program')=='' and p.get('task_tag') is False and p.get('test_path') is False for p in d.get('processes',[])) for d in devices)
  disappeared=allow_unreadable and any(d.get('foreign',0)>0 and any(p.get('exists') is False and p.get('metadata_read')=='UNAVAILABLE' for p in d.get('processes',[])) for d in devices)
  if not (identified or unreadable or disappeared):return False
 parsed=batch.get('harvest',[])
 return bool(parsed) and all(n.get('status')=='PASS' and not n.get('common_environment_error') and not n.get('errors') for n in parsed)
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
 if old['deployment_id']!=cfg['deployment_id']:
  sys.path.insert(0,str(root/'controller'))
  from pod_run_grouped_nightly import validate_control_adoption
  validate_control_adoption(dict(cfg,adopt_control_deployment=ADOPT_CONTROL_DEPLOYMENT),old['deployment_id'])
 if old['status']=='BLOCKED' and (ALLOW_CONFIRMED_FOREIGN_RESUME or ALLOW_INSPECTED_OCCUPANCY_RESUME):
  checked=[]
  for suffix in ('-d','-b'):
   p=state/('dispatch-nightly-'+previous+suffix)/'summary.json'
   if p.is_file():
    child=json.loads(p.read_text())
    if child['status']=='BLOCKED':
     assert confirmed_foreign_interruption(child,ALLOW_INSPECTED_OCCUPANCY_RESUME),'BLOCKER_IS_NOT_INSPECTED_OCCUPANCY_INTERRUPTION'
     checked.append(child['run_id'])
  assert checked,'BLOCKED_CHILD_EVIDENCE_MISSING'
  audit=root/'batch-watch';audit.mkdir(exist_ok=True)
  (audit/(previous+'-foreign-resume-audit.json')).write_text(json.dumps({'previous_run':previous,'checked_children':checked,'allows_unreadable_identity_retry':ALLOW_INSPECTED_OCCUPANCY_RESUME,'requires_two_fresh_idle_checks':True,'interrupted_batch_remains_pending':True},indent=2))
 else:assert old['status'] in ('INCOMPLETE','PASS','FAIL'),'PREVIOUS_COMMON_FAILURE_REQUIRES_INSPECTION'
 for suffix in ('-d','-b'):
  p=state/('dispatch-nightly-'+previous+suffix)/'summary.json'
  if p.is_file():
   released=json.loads(p.read_text()).get('npu_released_at')
   if released:
    remaining=calendar.timegm(time.strptime(released,'%Y-%m-%dT%H:%M:%SZ'))+60-time.time()
    if remaining>0:time.sleep(min(60,remaining))
 if old.get('cases_pending')==0 and old['status'] in ('PASS','FAIL') and len(old.get('suites',[]))==2:
  print(json.dumps({'node':0,'status':'MATRIX_COMPLETED','progress':old}));raise SystemExit(0)
run='pod94-batch-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+uuid.uuid4().hex[:6]
settings=dict(cfg,run_id=run,start=True,max_wall_seconds=MONITOR_SECONDS)
if ADOPT_CONTROL_DEPLOYMENT:settings['adopt_control_deployment']=ADOPT_CONTROL_DEPLOYMENT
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
report={k:summary.get(k) for k in ('run_id','status','reason','deployment_id','cases_passed','cases_carried','cases_failed','cases_pending','npu_test_run','suites')}
report.update(node=0,cleanup_confirmed=clean,results_directory=str(state/('all-nightly-'+run)),batch_window_seconds=270,cooldown_seconds=60)
(work/'latest.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
'''

def main(args):
    work=Path.cwd()/'five-minute-batch-run';transport=PodTransport(args,work)
    seconds=args.get('monitor_seconds',900);assert 600<=seconds<=28800
    fields='\n'.join(k+'='+repr(v) for k,v in dict(MONITOR_SECONDS=seconds,ALLOW_CONFIRMED_FOREIGN_RESUME=args.get('resume_after_confirmed_foreign',False),ALLOW_INSPECTED_OCCUPANCY_RESUME=args.get('resume_after_inspected_occupancy',False),ADOPT_CONTROL_DEPLOYMENT=args.get('adopt_control_deployment')).items())+'\n'
    result=transport.call(0,fields+REMOTE,seconds+240,'batch-run')
    (work/'summary.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
    safe=result.get('cleanup_confirmed',result.get('status')=='MATRIX_COMPLETED')
    return 0 if result.get('status') in ('INCOMPLETE','PASS','FAIL','MATRIX_COMPLETED') and safe and result.get('transport_exit')==0 else 2

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
