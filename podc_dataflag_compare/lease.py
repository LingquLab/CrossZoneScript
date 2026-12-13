"""Existing lock and reservation gate; host PID ownership traced to the mapped supervisor."""
import fcntl,json,select,shlex,sqlite3,subprocess,sys,time
from datetime import datetime,timezone
from pathlib import Path
from measurement_finished import finished
from pid_evidence import capture
from occupancy import inspect_devices
from ownership_guard import inspect_ownership
ROOT=Path(__file__).parent


def container_evidence(run_id,node):
    source='''import json,pathlib
folder=pathlib.Path(ROOT_VALUE)/'results'/RUN_VALUE
p=folder/('node'+NODE_VALUE+'-supervisor.json')
rows=[]
for rank in range(int(NODE_VALUE)*8,(int(NODE_VALUE)+1)*8):
 f=folder/('rank'+format(rank,'04d')+'.json')
 if f.is_file():rows.append(json.loads(f.read_text()))
print(json.dumps(dict(supervisor=json.loads(p.read_text()) if p.is_file() else None,rows=rows)))
'''.replace('ROOT_VALUE',repr(str(ROOT))).replace('RUN_VALUE',repr(run_id)).replace('NODE_VALUE',repr(node))
    p=subprocess.run(['docker','exec','-i','deepep_test','python3','-'],input=source,capture_output=True,text=True,timeout=12)
    assert p.returncode==0,'Cannot read task-owned container records'
    return json.loads(p.stdout)


def main():
    branch,bs,mode,run_id,node,port=sys.argv[1:]
    assert branch in ('faststart','dataflag') and bs in ('256','512','1024') and mode=='baseline' and node in tuple(map(str,range(8)))
    assert all(c.isalnum() or c in '-_' for c in run_id) and 1024<int(port)<65536
    cmd=['docker','exec','deepep_test','bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 '+shlex.join([str(ROOT/'launch.py'),branch,bs,mode,run_id,node,port])]
    with open('/tmp/megamoe-eight-npu.lock','a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:print('LEASE_BUSY',flush=True);return 75
        database=Path('/tmp/mindie-npu-coordinator/v1/coordinator.sqlite3')
        if database.is_file():
            db=sqlite3.connect('file:'+str(database)+'?mode=ro',uri=True,timeout=3)
            terminal={'released','cancelled','failed','expired','rejected','completed','succeeded'}
            blocked=any(row[0] not in terminal for row in db.execute('SELECT state FROM tasks')) or any(row[0] not in terminal for row in db.execute('SELECT state FROM holds')) or db.execute('SELECT COUNT(*) FROM ports').fetchone()[0]>0
            db.close()
            if blocked:print('LEASE_COORDINATOR_RESERVED',flush=True);return 75
        status=inspect_devices()
        if not status['all_idle']:print('LEASE_OCCUPIED '+json.dumps(status),flush=True);return 75
        c=json.loads(subprocess.check_output(['docker','inspect','--format','{{json .State}}','deepep_test'],text=True))
        namespace=(Path('/proc')/str(c['Pid'])/'ns/pid').readlink().as_posix()
        print('LEASE_READY',flush=True)
        if not select.select([sys.stdin],[],[],40)[0] or sys.stdin.readline().strip()!='RUN':return 75
        output=ROOT/'results'/run_id;output.mkdir(parents=True,exist_ok=True)
        observed=[];cached=None;began=time.monotonic();complete=False
        with (output/('host-node'+node+'.log')).open('w') as log:
            proc=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT)
            while True:
                try:proc.wait(timeout=5);break
                except subprocess.TimeoutExpired:pass
                reason=None
                try:
                    e=container_evidence(run_id,node)
                    complete=complete or finished(e['rows'],int(node),branch,int(bs))
                    if complete and time.monotonic()-began<630:continue
                    status=inspect_devices()
                    guard=inspect_ownership(status,e['supervisor'],namespace,ROOT,run_id,cached=cached)
                    cached=guard['supervisor_host_identity'] or cached
                    stamp=dict(observed_at_utc=datetime.now(timezone.utc).isoformat(),counts=status['counts'],**guard)
                    if guard['unknown_pids'] or 0<status['counts']['busy']<8:stamp['pid_details']=capture(status)
                    observed.append(stamp);(output/('host-node'+node+'-ownership-monitor.json')).write_text(json.dumps(observed,indent=2))
                    if guard['unknown_pids'] or status['counts']['indeterminate']:reason='unknown_occupancy_or_mapping'
                except Exception as exc:reason='ownership_probe_failed_'+type(exc).__name__
                if time.monotonic()-began>630:reason='own_supervisor_timeout'
                if reason:
                    # The marker is read by launch.py and only its own child process group is stopped.
                    source='import json,pathlib; p=pathlib.Path('+repr(str(output/('abort-node'+node+'.json')))+'); p.parent.mkdir(parents=True,exist_ok=True); p.write_text(json.dumps('+repr(dict(reason=reason,node=node))+'))'
                    p=subprocess.run(['docker','exec','deepep_test','python3','-c',source],capture_output=True,text=True,timeout=12)
                    assert p.returncode==0,'Failed to stop own run via supervisor'
                    proc.wait(timeout=40);break
        print('RUN_EXIT '+str(proc.returncode),flush=True);return proc.returncode

if __name__=='__main__':raise SystemExit(main())
