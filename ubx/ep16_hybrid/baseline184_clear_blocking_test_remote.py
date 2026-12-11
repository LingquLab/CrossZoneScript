"""Terminate only the previously identified HCCL benchmark manager and its exact MPI process tree."""
import json
import os
from pathlib import Path
import signal
import socket
import time

TARGETS={855029:('python','7958182'),900602:('sh','8036944'),
         900603:('mpirun','8036944'),900605:('hydra_pmi_proxy','8036944'),
         900606:('batch_send_recv','8036944'),900607:('batch_send_recv','8036944'),
         900608:('batch_send_recv','8036944'),900609:('batch_send_recv','8036944'),
         900610:('batch_send_recv','8036944'),900611:('batch_send_recv','8036944'),
         900612:('batch_send_recv','8036944'),900613:('batch_send_recv','8036944')}


def read_pid(pid):
    directory=Path('/proc')/str(pid)
    try:
        text=(directory/'stat').read_text();parts=text.rsplit(') ',1)[1].split()
        name=text.split(' (',1)[1].rsplit(') ',1)[0]
        return {'pid':pid,'name':name,'start':parts[19],'state':parts[0],'ppid':int(parts[1])}
    except FileNotFoundError:
        return None


def identity_matches(row):
    return row is not None and TARGETS[row['pid']]==(row['name'],row['start'])


def signal_exact(pid,number,events):
    row=read_pid(pid)
    if row is None or row['state']=='Z':return
    assert identity_matches(row),'PID identity changed; refusing to signal '+str(pid)
    try:os.kill(pid,number)
    except ProcessLookupError:return
    events.append({'pid':pid,'signal':signal.Signals(number).name})


assert socket.gethostname()=='root-184'
root=Path('/root/ubx-ep16-urma-ccfe74629aad')
receipt=root/'bs512-path-control-cleanup.json'
assert root.is_dir() and not receipt.exists(),'cleanup receipt exists; inspect saved effects instead of replaying'
observed={pid:read_pid(pid) for pid in TARGETS}
for pid,row in observed.items():
    assert row is None or identity_matches(row),'PID identity changed before cleanup'
    if row is None:continue
    directory=Path('/proc')/str(pid)
    executable=(directory/'exe').resolve().name
    cwd=(directory/'cwd').resolve().name
    arguments=[part.decode(errors='replace') for part in (directory/'cmdline').read_bytes().split(b'\0') if part]
    if pid==855029:
        assert cwd=='batchsendrecv' and any(Path(arg).name=='run_tests.py' for arg in arguments)
    elif pid in range(900606,900614):
        assert executable=='batch_send_recv_test' and cwd=='hccl_test'
    elif pid==900603:assert executable=='mpiexec.hydra' and cwd=='hccl_test'
    elif pid==900605:assert executable=='hydra_pmi_proxy' and cwd=='hccl_test'
    elif pid==900602:assert executable=='dash' and cwd=='hccl_test'
    row['executable_basename']=executable;row['cwd_basename']=cwd
if observed[855029] is not None:
    children={}
    for directory in Path('/proc').iterdir():
        if not directory.name.isdecimal():continue
        try:row=read_pid(int(directory.name))
        except (OSError,ValueError,IndexError):continue
        if row is not None:children.setdefault(row['ppid'],set()).add(row['pid'])
    pending=[855029];descendants=set()
    while pending:
        pid=pending.pop()
        for child in children.get(pid,set())-descendants:
            descendants.add(child);pending.append(child)
    assert descendants<=set(TARGETS),'benchmark process tree changed; no signals sent'
result={'host':'root@90.90.93.184','read_only':False,'npu_work_launched':False,
        'authorization':'user previously allowed cleanup of occupying tasks',
        'phase':'prepared','cleanup_completed':False,'signals':[],
        'targets':[row for row in observed.values() if row is not None]}


def save():
    temporary=receipt.with_suffix('.tmp')
    temporary.write_text(json.dumps(result,separators=(',',':')))
    temporary.replace(receipt)


save()
try:
    # End the dedicated benchmark manager first so it cannot enqueue another MPI test.
    signal_exact(855029,signal.SIGTERM,result['signals']);save()
    deadline=time.monotonic()+3
    while time.monotonic()<deadline:
        row=read_pid(855029)
        if row is None or row['state']=='Z':break
        time.sleep(.2)
    row=read_pid(855029)
    if row is not None and row['state']!='Z':
        signal_exact(855029,signal.SIGKILL,result['signals']);save()
    for pid in (900603,900605,*range(900606,900614),900602):
        signal_exact(pid,signal.SIGTERM,result['signals']);save()
    deadline=time.monotonic()+8
    while time.monotonic()<deadline:
        alive=[row for pid in TARGETS if (row:=read_pid(pid)) is not None and row['state']!='Z']
        if not alive:break
        time.sleep(.5)
    for pid in TARGETS:
        row=read_pid(pid)
        if row is not None and row['state']!='Z':
            signal_exact(pid,signal.SIGKILL,result['signals']);save()
    result['phase']='verify device release';save()
    deadline=time.monotonic()+60;idle_samples=0;last=None
    while True:
        last=sample()
        busy=[[row['device'],row.get('pids',[])] for row in last['devices'] if row['state']=='busy']
        unknown=[row['device'] for row in last['devices'] if row['state']=='unknown']
        idle_samples=idle_samples+1 if not busy and not unknown else 0
        if idle_samples>=2 or time.monotonic()>=deadline:break
        time.sleep(1)
    remaining=[row for pid in TARGETS if (row:=read_pid(pid)) is not None and row['state']!='Z']
    assert not remaining,'identified test processes did not terminate'
    result.update(cleanup_completed=True,phase='complete',ready=idle_samples>=2,
                  busy=busy,unknown=unknown,idle_samples=idle_samples,completed_epoch_ms=round(time.time()*1000))
    save()
except BaseException as error:
    result.update(phase='failed',error=type(error).__name__+': '+str(error));save()
    raise
print(json.dumps(result,separators=(',',':')))
