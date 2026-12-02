"""Terminate only processes currently reported on the authorized .79 NPU devices 0..15."""
import concurrent.futures
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import sys


def query(device):
    p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
    assert p.returncode==0 and re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)',p.stdout),'indeterminate NPU query'
    pids = [int(pid) for pid in re.findall(r'Process id\s*:\s*([0-9]+)', p.stdout)]
    assert pids or 'No process in device.' in p.stdout, 'unrecognized NPU process state'
    return {'device': device, 'pids': pids}


def inventory():
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(query,range(16)))


def identity(pid):
    try:
        # starttime protects against a PID being reused between collection and signaling.
        fields=Path('/proc/'+str(pid)+'/stat').read_text().rpartition(')')[2].split()
        return fields[19]
    except FileNotFoundError:
        return None


before=inventory()
pids=sorted({pid for row in before for pid in row['pids']})
assert os.getpid() not in pids and os.getppid() not in pids
processes = []
for pid in pids:
    start = identity(pid)
    try:
        name = (Path('/proc') / str(pid) / 'comm').read_text().strip()
    except FileNotFoundError:
        name = 'exited'
    processes.append({'pid': pid, 'starttime': start, 'comm': name})
terminated=[]
forced=[]
for item in processes:
    if item['starttime'] is not None and identity(item['pid'])==item['starttime']:
        try:
            os.kill(item['pid'],signal.SIGTERM)
            terminated.append(item['pid'])
        except ProcessLookupError:
            pass
end=time.monotonic()+8
while time.monotonic()<end and any(identity(p['pid'])==p['starttime'] and p['starttime'] is not None for p in processes):
    time.sleep(0.25)
for item in processes:
    if item['starttime'] is not None and identity(item['pid'])==item['starttime']:
        try:
            os.kill(item['pid'],signal.SIGKILL)
            forced.append(item['pid'])
        except ProcessLookupError:
            pass
end=time.monotonic()+60
while True:
    after=inventory()
    idle=all(not row['pids'] for row in after)
    if idle or time.monotonic()>=end:
        break
    time.sleep(2)
result={'host':'90.90.93.79','before':before,'processes':processes,'sigterm':terminated,'sigkill':forced,
        'after':after,'all_idle':idle}
(Path(sys.argv[1])/'cleanup-before-run.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result),flush=True)
assert idle,'devices are not idle after authorized cleanup; no benchmark started'
