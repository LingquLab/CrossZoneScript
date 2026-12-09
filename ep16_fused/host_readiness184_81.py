"""Read-only readiness check for the two EP16 validation hosts."""
import concurrent.futures
import json
import subprocess

from transport import find_ssh

REMOTE = r'''
import concurrent.futures
import json
import pathlib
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
    devices = list(pool.map(query, range(16)))
ids = sorted({pid for item in devices for pid in item['pids']})
processes = []
for pid in ids[:32]:
    p = subprocess.run(['ps', '-p', str(pid), '-o', 'pid=,ppid=,stat=,etime=,comm='],
                       capture_output=True, text=True, timeout=5)
    if p.stdout.strip():
        processes.append(p.stdout.strip())

roots = [pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host81-v1/ll-st-bs32-m256-clock-v1'),
         pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1')]
receipts = []
for root in roots:
    file = root / 'prepare-receipt.json'
    if file.is_file():
        row = json.loads(file.read_text())
        receipts.append({'root': str(root), 'status': row.get('status'),
                         'revision': row.get('revision'), 'python': row.get('python'),
                         'cann': row.get('cann'), 'sdk': row.get('sdk'),
                         'runtime_exists': pathlib.Path(row.get('python') or '/nonexistent').is_file(),
                         'checker_exists': (root / 'check_npu_status.py').is_file(),
                         'command9_exists': (root / 'test-command-attempt9.json').is_file()})
ib = pathlib.Path('/sys/class/infiniband')
gids = []
for path in sorted(ib.glob('*/ports/1/gids/1')):
    ndev = path.parent.parent / 'gid_attrs/ndevs/1'
    gids.append({'device': path.parents[3].name, 'gid1': path.read_text().strip(),
                 'interface': ndev.read_text().strip() if ndev.is_file() else None})
print(json.dumps({'devices': devices, 'processes': processes, 'receipts': receipts,
                  'gids': gids[:16]}, separators=(',', ':')))
'''


def inspect(host):
    p = subprocess.run([*find_ssh(host), 'python3 -'], input=REMOTE,
                       capture_output=True, text=True, timeout=90)
    if p.returncode:
        return {'host': host, 'error': p.stderr[-300:], 'rc': p.returncode}
    return {'host': host, **json.loads(p.stdout)}


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(inspect, ['90.90.93.81', '90.90.93.184']))
print(json.dumps({'read_only': True, 'hosts': results}, separators=(',', ':')))
