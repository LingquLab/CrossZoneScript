"""Stop only the cancelled PR43 EP64 task's processes; never stop containers or other jobs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json
from pathlib import Path

from transport import WORK,TASK,HOSTS,CONTAINER,rpc

REMOTE = r'''import json,os,pathlib,signal,subprocess,time
TASK=TASK_VALUE
LEASE=LEASE_VALUE
NAME=CONTAINER_VALUE
r=dict(container_running=False,worker_groups_signalled=[],host_leases_signalled=[],remaining_task_processes=[],pass_=False)
p=subprocess.run(['docker','inspect','--format','{{.State.Running}}',NAME],capture_output=True,text=True,timeout=10)
r['container_running']=p.returncode==0 and p.stdout.strip()=='true'
if r['container_running']:
    inside=INNER_VALUE
    p=subprocess.run(['docker','exec','-i',NAME,'python3','-'],input=inside,capture_output=True,text=True,timeout=35)
    assert p.returncode==0,'container task cleanup failed'
    r['container_cleanup']=json.loads(p.stdout)
    assert r['container_cleanup']['remaining_task_processes']==[],'task workers remain in container'
# Match an argv element exactly; the helper itself is invoked as python3 -.
def leases():
    found=[]
    for d in pathlib.Path('/proc').iterdir():
        if not d.name.isdigit():continue
        try:
            argv=(d/'cmdline').read_bytes().split(b'\0')
            if LEASE.encode() in argv:found.append(int(d.name))
        except OSError:pass
    return found
for pid in leases():
    try:os.kill(pid,signal.SIGTERM);r['host_leases_signalled'].append(pid)
    except ProcessLookupError:pass
limit=time.monotonic()+10
while leases() and time.monotonic()<limit:time.sleep(.2)
r['remaining_host_leases']=leases()
r['pass_']=not r['remaining_host_leases']
print(json.dumps(r))
'''
INNER = r'''import json,os,pathlib,signal,time
TASK=TASK_VALUE
# This task uses a separate setsid process group for each torchrun supervisor.
def workers():
    found=[]
    for d in pathlib.Path('/proc').iterdir():
        if not d.name.isdigit():continue
        try:
            argv=(d/'cmdline').read_bytes().split(b'\0')
            if (TASK+'/worker.py').encode() in argv:found.append(int(d.name))
        except OSError:pass
    return found
sent=[]
for p in (pathlib.Path(TASK)/'results').glob('*/node*-supervisor.json'):
    item=json.loads(p.read_text());pid=item['pid']
    try:
        argv=(pathlib.Path('/proc')/str(pid)/'cmdline').read_bytes().split(b'\0')
        if (TASK+'/worker.py').encode() in argv and os.getpgid(pid)==pid:
            os.killpg(pid,signal.SIGTERM);sent.append(pid)
    except (OSError,ProcessLookupError):pass
limit=time.monotonic()+10
while workers() and time.monotonic()<limit:time.sleep(.2)
# Escalate only the previously verified task-owned process groups if still present.
for pid in sent:
    if pid in workers():
        try:os.killpg(pid,signal.SIGKILL)
        except ProcessLookupError:pass
limit=time.monotonic()+5
while workers() and time.monotonic()<limit:time.sleep(.2)
print(json.dumps(dict(worker_groups_signalled=sent,remaining_task_processes=workers())))
'''


def stop_host(host):
    inner=INNER.replace('TASK_VALUE',repr(TASK))
    remote=REMOTE.replace('TASK_VALUE',repr(TASK)).replace('LEASE_VALUE',repr('/tmp/codex-pr43-44dfea9-64p/lease.py')).replace('CONTAINER_VALUE',repr(CONTAINER)).replace('INNER_VALUE',repr(inner))
    try:return dict(host=host,**rpc(host,remote,65))
    except Exception as exc:return dict(host=host,pass_=False,error_type=type(exc).__name__,error=str(exc)[-700:])


def main():
    with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(stop_host,HOSTS))
    previous={}
    for name in ('environment-resume-state.json','benchmark-state.json'):
        p=WORK/name
        if p.exists():
            s=json.loads(p.read_text());previous[name]={k:s[k] for k in ('stage','pass_','test_started','run_id','resumed_hosts') if k in s}
    result=dict(stage='cancelled_ep64_process_cleanup_complete',pass_=all(n['pass_'] for n in nodes),
                observed_at_utc=datetime.now(timezone.utc).isoformat(),nodes=nodes,previous_states=previous,
                test_relaunched=False,containers_stopped=False,devices_reset=False)
    path=WORK/'cancel-cleanup-state.json';result['state_path']=str(path)
    path.write_text(json.dumps(result,indent=2));print(json.dumps(result))
    return 0 if result['pass_'] else 1


if __name__=='__main__':raise SystemExit(main())
