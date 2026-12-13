"""Hold the existing cooperative host resource lock only while running a prepared case."""
import fcntl,json,select,shlex,sqlite3,subprocess,sys,time
from datetime import datetime,timezone
from ownership_guard import inspect_ownership
from pathlib import Path
from occupancy import inspect_devices
ROOT=Path(__file__).parent

def main():
 branch,bs,mode,run_id,node,port=sys.argv[1:]
 assert branch in ('a','b') and bs in ('256',) and mode in ('baseline','profile','mte-baseline') and node in tuple(map(str,range(8)))
 assert all(c.isalnum() or c in '-_' for c in run_id) and 1024<int(port)<65536
 cmd=['docker','exec','deepep_test','bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 '+shlex.join([str(ROOT/'launch.py'),branch,bs,mode,run_id,node,port])]
 completion_cmd=['docker','exec','deepep_test','python3',str(ROOT/'measurement_finished.py'),run_id,node,branch,bs]
 abort_cmd=['docker','exec','-i','deepep_test','python3',str(ROOT/'request_abort.py'),run_id]
 with open('/tmp/megamoe-eight-npu.lock','a') as lock:
  try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:print('LEASE_BUSY',flush=True);return 75
  database=Path('/tmp/mindie-npu-coordinator/v1/coordinator.sqlite3')
  if database.is_file():
   db=sqlite3.connect('file:'+str(database)+'?mode=ro',uri=True,timeout=3)
   terminal={'released','cancelled','failed','expired','rejected','completed','succeeded'}
   blocked=any(row[0] not in terminal for row in db.execute('SELECT state FROM tasks'))
   blocked=blocked or any(row[0] not in terminal for row in db.execute('SELECT state FROM holds'))
   blocked=blocked or db.execute('SELECT COUNT(*) FROM ports').fetchone()[0]>0
   db.close()
   if blocked:print('LEASE_COORDINATOR_RESERVED',flush=True);return 75
  status=inspect_devices()
  if not status['all_idle']:print('LEASE_OCCUPIED '+json.dumps(status),flush=True);return 75
  print('LEASE_READY',flush=True)
  if not select.select([sys.stdin],[],[],40)[0] or sys.stdin.readline().strip()!='RUN':return 75
  output=ROOT/'results'/run_id;output.mkdir(parents=True,exist_ok=True)
  observations=[];began=time.monotonic();measurement_finished=False
  with (output/('host-node'+node+'.log')).open('w') as stream:
   p=subprocess.Popen(cmd,stdout=stream,stderr=subprocess.STDOUT)
   while True:
    try:p.wait(timeout=5);break
    except subprocess.TimeoutExpired:pass
    if not measurement_finished:
     completion=subprocess.run(completion_cmd,capture_output=True,text=True,timeout=15)
     measurement_finished=completion.returncode==0 and json.loads(completion.stdout).get('measurement_finished') is True
     if measurement_finished:
      observations.append(dict(observed_at_utc=datetime.now(timezone.utc).isoformat(),phase='measurement_complete_waiting_for_teardown'))
      (output/('host-node'+node+'-ownership-monitor.json')).write_text(json.dumps(observations,indent=2))
    # External work arriving after verified measurements cannot invalidate their Events.
    if measurement_finished and time.monotonic()-began<=630:continue
    status=inspect_devices();guard=inspect_ownership(status,ROOT,run_id)
    observed=dict(observed_at_utc=datetime.now(timezone.utc).isoformat(),counts=status['counts'],**guard)
    observations.append(observed)
    (output/('host-node'+node+'-ownership-monitor.json')).write_text(json.dumps(observations,indent=2))
    if guard['external_pids'] or status['counts']['indeterminate'] or time.monotonic()-began>630:
     reason=dict(reason='external_occupancy_or_unknown_state' if time.monotonic()-began<=630 else 'supervisor_timeout',node=node,observation=observed)
     q=subprocess.run(abort_cmd,input=json.dumps(reason),text=True,capture_output=True,timeout=15)
     assert q.returncode==0,'Failed to request own supervisor stop'
     p.wait(timeout=45);break
  print('RUN_EXIT '+str(p.returncode),flush=True);return p.returncode

if __name__=='__main__':raise SystemExit(main())
