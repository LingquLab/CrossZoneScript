"""Stop user-authorized NPU occupants and their MPI proxies after identity checks.

Only current proc-mem PIDs and a verified MPI ancestor are targets. Login shells,
sshd, unrelated ancestors and recycled PIDs are never signalled.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


def identity(pid):
    try:
        stat=(Path('/proc')/str(pid)/'stat').read_text();tail=stat.rsplit(') ',1)[1].split()
        return dict(pid=pid,name=stat.split(' (',1)[1].rsplit(') ',1)[0],state=tail[0],ppid=int(tail[1]),start=tail[19])
    except (OSError,IndexError,ValueError):return None


def query(device):
    run=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
    assert run.returncode==0 and re.search(rf'NPU ID\s*:\s*{device}\b',run.stdout),'NPU identity indeterminate'
    pids={int(p) for p in re.findall(r'Process id\s*:\s*(\d+)',run.stdout,re.I)}
    assert pids or 'No process in device' in run.stdout,'NPU occupancy indeterminate'
    return pids


def snapshot():
    with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(query,range(16)))
    return {device:sorted(pids) for device,pids in enumerate(rows) if pids}


def targets(pids):
    workers={};supervisors={}
    protected={0,1,os.getpid(),os.getppid()}
    for pid in sorted(pids):
        row=identity(pid)
        if row is None:continue
        assert pid not in protected and row['name'] not in ('sshd','bash','sh','zsh'),'protected process is not a cleanup target'
        workers[pid]=row;ancestor=row['ppid'];seen=set()
        for _ in range(6):
            if ancestor<=1 or ancestor in seen:break
            seen.add(ancestor);parent=identity(ancestor)
            if parent is None or parent['name'] in ('sshd','bash','sh','zsh'):break
            if parent['name']=='hydra_pmi_proxy':
                assert ancestor not in protected
                supervisors[ancestor]=parent;break
            ancestor=parent['ppid']
    return list(supervisors.values())+list(workers.values())


def signal_same(row,sig):
    current=identity(row['pid'])
    if current is None or current['start']!=row['start'] or current['name']!=row['name'] or current['state']=='Z':return False
    try:os.kill(row['pid'],sig);return True
    except ProcessLookupError:return False


def main():
    root=Path(sys.argv[1]);attempt=int(sys.argv[2]);assert 1<=attempt<=99
    assert root.name=='ubx-ep16-urma-9aff0811a168' and (root/'build-status.txt').read_text().strip()=='complete 0'
    log=root/f'nda-authorized-cleanup-{attempt}.json'
    with log.open('x') as out:out.write('{}')
    report=dict(authorized=True,initial=snapshot(),term_sent=0,kill_sent=0,observed=[])
    for _ in range(3):
        busy=snapshot()
        if not busy:
            time.sleep(1)
            if not snapshot():break
            continue
        rows=targets({pid for pids in busy.values() for pid in pids});report['observed'].extend(rows)
        for sig,key in ((signal.SIGTERM,'term_sent'),(signal.SIGKILL,'kill_sent')):
            for row in rows:
                report[key]+=signal_same(row,sig)
            time.sleep(3)
        log.write_text(json.dumps(report))
    deadline=time.monotonic()+25;idle=0
    while time.monotonic()<deadline and idle<2:
        busy=snapshot()
        if busy:idle=0
        else:idle+=1
        time.sleep(1)
    report['remaining']=snapshot();report['idle_samples']=idle
    log.write_text(json.dumps(report))
    assert not report['remaining'] and idle>=2,'NPU occupancy persists; cleanup evidence retained'
    print(json.dumps(report,separators=(',',':')))


if __name__=='__main__':main()
