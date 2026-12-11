"""Clear only the eight rdma_demo identities saved by the current server79 occupancy check."""
import json
import os
from pathlib import Path
import signal
import socket
import sys
import time

assert socket.gethostname()=='root-79'
config=json.loads(sys.argv[1]);expected={int(pid):stamp for pid,stamp in config['identities'].items()}
devices=[183461,183540,183615,183716,183811,183886,183965,184034]
assert set(expected)==set(devices) and all(stamp.isdecimal() for stamp in expected.values())
root=Path('/root/ubx-ep16-urma-904079d14f44')
receipt=root/'bs32-clear-observed-rdma-demo.json'
assert root.is_dir() and not receipt.exists() and not (root/'bs32-full-nda0-urma-1').exists(),'existing effects; inspect before replay'


def identity(pid):
    try:
        text=(Path('/proc')/str(pid)/'stat').read_text();parts=text.rsplit(') ',1)[1].split()
        return {'pid':pid,'name':text.split(' (',1)[1].rsplit(') ',1)[0],'start':parts[19],'state':parts[0]}
    except FileNotFoundError:return None


def verified(pid):
    row=identity(pid)
    if row is None or row['state']=='Z':return None
    assert row['name']=='rdma_demo' and row['start']==expected[pid],'observed demo PID identity changed'
    assert (Path('/proc')/str(pid)/'exe').resolve(strict=True).name=='rdma_demo','observed demo executable changed'
    return row


current=sample()
assert all(row['state']!='unknown' for row in current['devices']),'NPU occupancy unreadable; no signals sent'
for row in current['devices']:
    allowed={devices[row['device']]} if row['device']<8 else set()
    assert set(row.get('pids',[]))<=allowed,'occupying workload changed; no signals sent'
observed=[row for pid in devices if (row:=verified(pid)) is not None]
result={'host':'root@90.90.93.79','cleanup_completed':False,'ready':False,'phase':'prepared',
        'authorization':'user previously allowed cleanup of occupying tasks',
        'npu_work_launched':False,'targets':observed,'signals':[]}


def save():
    temporary=receipt.with_suffix('.tmp');temporary.write_text(json.dumps(result));temporary.replace(receipt)


def send(pid,number):
    if verified(pid) is None:return
    try:os.kill(pid,number)
    except ProcessLookupError:return
    result['signals'].append({'pid':pid,'signal':signal.Signals(number).name});save()


save()
try:
    for pid in devices:send(pid,signal.SIGTERM)
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        if not any(verified(pid) is not None for pid in devices):break
        time.sleep(.2)
    for pid in devices:send(pid,signal.SIGKILL)
    deadline=time.monotonic()+15;empty=0
    while True:
        current=sample()
        busy=[[row['device'],row.get('pids',[])] for row in current['devices'] if row['state']=='busy']
        unknown=[row['device'] for row in current['devices'] if row['state']=='unknown']
        empty=empty+1 if not busy and not unknown else 0
        if empty>=2 or time.monotonic()>=deadline:break
        time.sleep(.5)
    result.update(phase='complete',cleanup_completed=True,ready=empty>=2,busy=busy,unknown=unknown,
                  idle_samples=empty,completed_epoch_ms=round(time.time()*1000))
    assert result['ready'],'devices not idle after the scoped cleanup; no BS32 launch'
except BaseException as error:
    result.update(phase='failed',error=type(error).__name__+': '+str(error))
save();print(json.dumps(result,separators=(',',':')))
raise SystemExit(0 if result['cleanup_completed'] and result['ready'] else 10)
