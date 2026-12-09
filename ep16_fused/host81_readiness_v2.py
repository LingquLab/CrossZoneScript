"""Read-only EP16 host81 readiness after a GID sysfs read error."""
import json
import subprocess

from transport import find_ssh

REMOTE = r'''
import concurrent.futures
import json
import pathlib
import re
import subprocess

root = pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host81-v1/ll-st-bs32-m256-clock-v1')
build = root.parent
receipts = {}
for key, file in [('build', build / 'build-receipt.json'),
                  ('prepare', root / 'prepare-receipt.json')]:
    if file.is_file():
        row = json.loads(file.read_text())
        receipts[key] = {name: row.get(name) for name in
                         ('status', 'revision', 'python', 'cann', 'sdk', 'phase')}
        if key == 'prepare':
            receipts[key]['runtime_exists'] = pathlib.Path(row.get('python') or '/nonexistent').is_file()
            receipts[key]['checker_exists'] = (root / 'check_npu_status.py').is_file()
            receipts[key]['command9_exists'] = (root / 'test-command-attempt9.json').is_file()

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
ids = sorted({pid for row in devices for pid in row['pids']})
processes = []
for pid in ids[:32]:
    p = subprocess.run(['ps', '-p', str(pid), '-o', 'pid=,ppid=,stat=,etime=,comm='],
                       capture_output=True, text=True, timeout=5)
    if p.stdout.strip():
        processes.append(p.stdout.strip())

gids = []
for path in sorted(pathlib.Path('/sys/class/infiniband').glob('*/ports/1/gids/[13]')):
    try:
        gid = path.read_text().strip()
    except OSError as exc:
        gid = {'errno': exc.errno}
    ndev = path.parent.parent / 'gid_attrs' / 'ndevs' / path.name
    try:
        interface = ndev.read_text().strip()
    except OSError as exc:
        interface = {'errno': exc.errno}
    gids.append({'device': path.parents[3].name, 'index': int(path.name),
                 'gid': gid, 'interface': interface})

print(json.dumps({'receipts': receipts, 'devices': devices, 'processes': processes,
                  'gids': gids[:32]}, separators=(',', ':')))
'''

p = subprocess.run([*find_ssh('90.90.93.81'), 'python3 -'], input=REMOTE,
                   capture_output=True, text=True, timeout=90)
if p.returncode:
    raise RuntimeError('Host81 readiness failed: ' + p.stderr[-400:])
print(json.dumps({'read_only': True, 'host': '90.90.93.81', **json.loads(p.stdout)},
                 separators=(',', ':')))
