"""Read-only sampling of additional NPU PIDs during one owned phase worker."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import re
import subprocess
import time


def probe_device(device):
    row={'device':device,'state':'indeterminate','pids':[]}
    try:
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],
            capture_output=True,text=True,timeout=6,env={**os.environ,'LC_ALL':'C'})
        if p.returncode:return row
        pids=sorted(set(int(pid) for pid in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)))
        if pids and all(pid>0 for pid in pids):row.update(state='busy',pids=pids)
        elif not re.search(r'Process id\s*:',p.stdout) and re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)',p.stdout):
            row['state']='idle'
    except (OSError,subprocess.TimeoutExpired):pass
    return row


def process_identity(pid):
    text=(Path('/proc')/str(pid)/'stat').read_text()
    fields=text.rsplit(')',1)[1].split()
    return int(fields[1]),int(fields[19])


def owner_kind(pid,owner_pid,known_owned):
    try:
        parent,start=process_identity(pid)
    except (OSError,ValueError,IndexError):
        return 'owned_cached' if pid in known_owned else 'indeterminate'
    if known_owned.get(pid)==start:return 'owned'
    current=pid;seen=set()
    for _ in range(64):
        if current==owner_pid:
            known_owned[pid]=start
            return 'owned'
        if current<=1 or current in seen:return 'foreign'
        seen.add(current)
        try:current,_=process_identity(current)
        except (OSError,ValueError,IndexError):return 'indeterminate'
    return 'indeterminate'


def watch_phase(owner_pid,stop,records):
    owned={}
    with ThreadPoolExecutor(max_workers=8) as pool:
        while not stop.is_set():
            started=time.monotonic()
            try:
                rows=list(pool.map(probe_device,range(8)))
                for row in rows:
                    row['pid_kinds']={str(pid):owner_kind(pid,owner_pid,owned) for pid in row['pids']}
                records.append({'monotonic':started,'probe_seconds':time.monotonic()-started,'devices':rows})
            except Exception as error:
                records.append({'monotonic':started,'devices':[],'monitor_error':type(error).__name__})
            stop.wait(1)


def watch_summary(records):
    foreign=sorted({int(pid) for record in records for row in record['devices']
                    for pid,kind in row['pid_kinds'].items() if kind=='foreign'})
    unknown=sum(row['state']=='indeterminate' or 'indeterminate' in row['pid_kinds'].values()
                for record in records for row in record['devices'])
    times=[r['monotonic'] for r in records]
    errors=[r['monitor_error'] for r in records if 'monitor_error' in r]
    owned_devices=sorted({row['device'] for r in records for row in r['devices']
                          if any(kind in ('owned','owned_cached') for kind in row['pid_kinds'].values())})
    return {'polls':len(records),'device_observations':sum(len(r['devices']) for r in records),'foreign_pids':foreign[:32],'foreign_pid_count':len(foreign),
            'monitor_errors':errors[:8],'owned_devices_observed':owned_devices,
            'indeterminate_observations':unknown,
            'performance_valid':bool(records) and not foreign and not unknown and not errors and owned_devices==list(range(8)),
            'max_poll_gap_seconds':max((b-a for a,b in zip(times,times[1:])),default=0),
            'scope':'Periodic proc-mem samples of devices 0-7; own PIDs identified by ancestry to this phase worker. Not an exclusive device reservation.'}
