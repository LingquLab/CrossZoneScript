import subprocess

from transport import find_ssh

REMOTE = r'''
import concurrent.futures
import json
import re
import subprocess

def query(device):
    try:
        p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                           capture_output=True, text=True, timeout=12)
        ids = sorted({int(x) for x in re.findall(r'Process id\s*:\s*(\d+)', p.stdout)})
        return {'device': device, 'rc': p.returncode, 'pids': ids}
    except subprocess.TimeoutExpired:
        return {'device': device, 'rc': 124, 'pids': []}

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
    devices = sorted(pool.map(query, range(16)), key=lambda item: item['device'])
ids = sorted({pid for item in devices for pid in item['pids']})
processes = []
for pid in ids[:64]:
    p = subprocess.run(['ps', '-p', str(pid), '-o', 'pid=,ppid=,stat=,etime=,comm='],
                       capture_output=True, text=True, timeout=5)
    if p.stdout.strip():
        processes.append(p.stdout.strip())
print(json.dumps({'devices': devices, 'processes': processes}, separators=(',', ':')))
'''

p = subprocess.run([*find_ssh('90.90.93.184'), 'python3 -'], input=REMOTE,
                   text=True, capture_output=True, timeout=90)
if p.returncode:
    raise RuntimeError('Occupancy query failed: ' + p.stderr[-300:])
print(p.stdout.strip())
