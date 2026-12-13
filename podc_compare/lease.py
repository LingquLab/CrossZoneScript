"""Hold the existing cooperative host resource lock only while running a prepared case."""
import fcntl,json,select,shlex,sqlite3,subprocess,sys
from pathlib import Path
from occupancy import inspect_devices
ROOT=Path(__file__).parent

def main():
 branch,bs,mode,run_id,node,port=sys.argv[1:]
 assert branch in ('m128','m256') and bs in ('256','1024') and mode in ('baseline','profile') and node in tuple(map(str,range(8)))
 assert all(c.isalnum() or c in '-_' for c in run_id) and 1024<int(port)<65536
 cmd=['docker','exec','deepep_test','bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 '+shlex.join([str(ROOT/'launch.py'),branch,bs,mode,run_id,node,port])]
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
  with (output/('host-node'+node+'.log')).open('w') as stream:
   p=subprocess.run(cmd,stdout=stream,stderr=subprocess.STDOUT,timeout=650)
  print('RUN_EXIT '+str(p.returncode),flush=True);return p.returncode

if __name__=='__main__':raise SystemExit(main())
