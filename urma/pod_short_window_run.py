"""短时插空运行已部署矩阵；逐例结果沿用原控制器，阶段间释放资源。"""
import argparse
import json
from pathlib import Path

from pod_transport import PodTransport

REMOTE = r'''
import concurrent.futures,json,os,pathlib,subprocess,sys,time
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5')
sys.path.insert(0,str(root/'controller'))
from pod_transport import PodTransport
from nightly_status import read_status
cfg=json.loads((root/'cluster.json').read_text());state=root/'state'
ready=state/('dispatch-nightly-ready-'+cfg['revision'][:12])
watch=root/'short-watch';watch.mkdir(exist_ok=True)
assert not (root/'NEEDS_SYNC.json').exists(),'INCOMPLETE_DEPLOYMENT'
assert not (state/'nightly-suite.active.json').exists(),'EXISTING_CONTROLLER_REQUIRES_INSPECTION'
assert not (watch/'active.lock').exists(),'WATCHER_ALREADY_ACTIVE_OR_RECOVERY_REQUIRED'
fd=os.open(watch/'active.lock',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
with os.fdopen(fd,'w') as f:json.dump({'pid':os.getpid()},f)
transport=PodTransport(cfg,watch/'transport')
body=(root/'controller/remote_dispatch_control.py').read_text()
report=dict(status='MONITORING',npu_test_run=False,poll_seconds=5,monitor_seconds=MONITOR_SECONDS,
            soft_launch_seconds=45,force_stop_seconds=180,cooldown_seconds=120,windows=[])
end=time.monotonic()+MONITOR_SECONDS;previous=None;process=None;safe=True
def load(path):return json.loads(path.read_text()) if path.is_file() else {}
def save():
 report['updated_at']=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
 p=watch/'heartbeat.tmp';p.write_text(json.dumps(report,indent=2));p.replace(watch/'heartbeat.json')
def calls(action,run_id,revision,suite='dispatch',extra=None):
 def one(node):
  c=dict(cfg,node=node,action=action,run_id=run_id,revision=revision,suite=suite,seed=cfg['host'])
  c.update(extra or {})
  return transport.call(node,'CONFIG='+repr(c)+'\n'+body,35,action)
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:return list(pool.map(one,range(8)))
def sleep_checked(seconds):
 until=min(end,time.monotonic()+seconds)
 while time.monotonic()<until:
  if (watch/'stop.requested').exists():return False
  time.sleep(min(5,max(0,until-time.monotonic())))
 return True
try:
 assert not (watch/'stop.requested').exists(),'WATCH_STOP_REQUEST_PRESENT'
 latest=load(ready/'current-run.json')
 if latest:
  old=load(state/('all-nightly-'+latest['run_id'])/'summary.json')
  assert old and old.get('deployment_id')==cfg['deployment_id'],'PREVIOUS_RUN_UNVERIFIED'
  assert old['status'] in ('PASS','FAIL','INCOMPLETE'),'PREVIOUS_COMMON_FAILURE_REQUIRES_INSPECTION'
  previous=latest['run_id']
 consecutive=0
 while time.monotonic()<end and not (watch/'stop.requested').exists():
  if previous:
   progress=read_status(ready);report['progress']=progress
   old_summary=load(state/('all-nightly-'+previous)/'summary.json')
   if progress['cases_pending']==0 and old_summary.get('status') in ('PASS','FAIL') and len(old_summary.get('suites',[]))==2:
    report['status']='MATRIX_COMPLETED';break
  tick=time.monotonic();rows=calls('gate','short-occupancy',cfg['revision'])
  known=all(r.get('status')=='OBSERVED' and len(r.get('devices',[]))==8 for r in rows)
  idle=sum(d.get('state')=='idle' for r in rows for d in r.get('devices',[]))
  report.update(idle_cards=idle,unknown_cards=64-sum(d.get('state') in ('idle','busy') for r in rows for d in r.get('devices',[])),
                occupancy=[{'node':r['node'],'status':r.get('status'),'states':[d.get('state') for d in r.get('devices',[])]} for r in rows])
  if not known:
   report.update(status='BLOCKED',reason='OCCUPANCY_UNKNOWN');break
  consecutive=consecutive+1 if idle==64 else 0
  report.update(status='WAITING_IDLE',consecutive_idle=consecutive);save()
  if consecutive<2:
   sleep_checked(max(0,5-(time.monotonic()-tick)));continue
  if time.monotonic()+450>=end:
   report['status']='WAITING_NEXT_MONITOR_WINDOW';save();sleep_checked(5);continue
  run_id='pod94-short-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())
  settings=dict(cfg,run_id=run_id,start=True,max_wall_seconds=600)
  if previous:settings['resume_run_id']=previous
  path=watch/(run_id+'.json');path.write_text(json.dumps(settings,indent=2))
  (ready/'current-run.json').write_text(json.dumps({'run_id':run_id}))
  work=state/('all-nightly-'+run_id)
  window=dict(run_id=run_id,status='STARTING',soft_stop_requested=False,forced_stop_requested=False)
  report['windows'].append(window);report.update(status='RUNNING_WINDOW');save()
  first_launch=None;launched=time.monotonic();forced=False
  with (watch/(run_id+'.log')).open('w') as log:
   process=subprocess.Popen([sys.executable,str(root/'controller/pod_run_all_nightly.py'),'--args-file',str(path)],cwd=state,stdout=log,stderr=subprocess.STDOUT)
   while process.poll() is None:
    summary=load(work/'summary.json');child_id=summary.get('active_run_id')
    child=load(state/('dispatch-nightly-'+child_id)/'summary.json') if child_id else {}
    if child.get('npu_test_run') or child.get('status')=='RUNNING':
     if first_launch is None:first_launch=time.monotonic()
     report['npu_test_run']|=child.get('npu_test_run',False)
    elapsed=time.monotonic()-(first_launch if first_launch is not None else launched)
    stopping=(first_launch is not None and elapsed>=45) or time.monotonic()-launched>=240 or (watch/'stop.requested').exists()
    if stopping:
     work.mkdir(exist_ok=True);(work/'stop.requested').touch();window['soft_stop_requested']=True
    if first_launch is not None and elapsed>=180 and not forced:
     current=child.get('active_case');item=child.get('cases',{}).get(current,{})
     if current and item.get('status')=='RUNNING':
      attempt='case'+str(len(child.get('attempts',[]))+1).zfill(4)+'-'+item['phase']
      stopped=calls('stop',child_id,child['revision'],summary['active_suite'],{'attempt':attempt})
      window['forced_stop_requested']=True;window['force_stop_confirmed']=all(r.get('status')=='PASS' and r.get('owned_remaining')==0 for r in stopped)
      forced=True
    report['progress']=read_status(ready);window.update(status=summary.get('status','STARTING'),elapsed_since_launch=round(elapsed,1));save()
    if time.monotonic()-launched>=450:
     safe=False;raise RuntimeError('CONTROLLER_STOP_NOT_CONFIRMED')
    time.sleep(5)
  process=None
  summary=load(work/'summary.json');assert summary,'WINDOW_RESULT_MISSING'
  clean=True
  for suffix in ('-d','-b'):
   child=load(state/('dispatch-nightly-'+run_id+suffix)/'summary.json')
   if child:
    clean &= len(child.get('cleanup',[]))==8 and all(r.get('status')=='PASS' and r.get('owned_remaining')==0 for r in child['cleanup'])
  safe=clean and not (state/'nightly-suite.active.json').exists()
  window.update(status=summary['status'],reason=summary.get('reason'),cleanup_confirmed=safe)
  report['progress']=read_status(ready);report['npu_test_run']|=summary.get('npu_test_run',False);save()
  assert safe,'CLEANUP_NOT_CONFIRMED'
  if summary['status'] not in ('PASS','FAIL','INCOMPLETE'):
   report.update(status='BLOCKED',reason=summary.get('reason'));break
  if summary.get('reason') not in (None,'STOP_REQUESTED','TOTAL_TIME_LIMIT'):
   report.update(status='BLOCKED',reason=summary['reason']);break
  if window['forced_stop_requested']:
   report.update(status='BLOCKED',reason='FORCED_STOP_REQUIRES_INSPECTION');break
  previous=run_id;consecutive=0
  if report['progress']['cases_pending']==0 and summary.get('status') in ('PASS','FAIL') and len(summary.get('suites',[]))==2:
   report['status']='MATRIX_COMPLETED';break
  report['status']='COOLDOWN';save()
  if not sleep_checked(120):break
 else:report['status']='STOPPED' if (watch/'stop.requested').exists() else 'MONITOR_WINDOW_ENDED'
except Exception as exc:
 report.update(status='BLOCKED',reason=type(exc).__name__+':'+str(exc)[:160])
finally:
 if process is not None and process.poll() is None:safe=False
 report['cleanup_confirmed']=safe;save()
 if safe:(watch/'active.lock').unlink(missing_ok=True)
print(json.dumps(report))
'''


def main(args):
    work=Path.cwd()/'short-window-session'
    transport=PodTransport(args,work)
    seconds=args.get('monitor_seconds',900);assert 600<=seconds<=1800
    report=transport.call(0,'MONITOR_SECONDS='+repr(seconds)+'\n'+REMOTE,seconds+240,'short-window')
    (work/'summary.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
    return 2 if report.get('status') in ('BLOCKED','UNKNOWN') or report.get('transport_exit')!=0 else 0


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
