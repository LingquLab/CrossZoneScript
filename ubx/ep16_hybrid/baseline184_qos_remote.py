"""Bounded DCB and pause queries; no setters, NPU launches or process signals."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess


def query(argv):
    tool = shutil.which(argv[0])
    if not tool:
        return {'available': False}
    try:
        result = subprocess.run([tool, *argv[1:]], capture_output=True, text=True, timeout=7)
    except subprocess.TimeoutExpired:
        return {'available': True, 'timed_out': True}
    row = {'available': True, 'exit_code': result.returncode}
    if result.returncode == 0:
        try:
            row['data'] = json.loads(result.stdout)
        except ValueError:
            row['lines'] = result.stdout.splitlines()[:32]
    else:
        row['error'] = re.sub(r'[\x00-\x1f\x7f]', ' ', result.stderr)[:240]
    assert len(json.dumps(row).encode()) < 5000, 'unexpectedly large query output'
    return row


def inspect(nic):
    pci = (nic / 'device').resolve().name
    netdevs = sorted(path.name for path in (nic / 'device/net').glob('*'))
    assert len(netdevs) <= 2
    result = {'nic': nic.name, 'pci': pci, 'netdevs': []}
    for netdev in netdevs:
        path = Path('/sys/class/net') / netdev
        row = {'netdev': netdev, 'mtu': int((path / 'mtu').read_text())}
        for kind in ('pfc', 'app', 'ets', 'dcbx'):
            row[kind] = query(['dcb', '-j', kind, 'show', 'dev', netdev])
        row['pause'] = query(['ethtool', '-a', netdev])
        result['netdevs'].append(row)
    return result


assert socket.gethostname() == 'root-184'
nics = sorted(Path('/sys/class/infiniband').glob('hrn5_*'))
assert len(nics) == 8
with ThreadPoolExecutor(max_workers=8) as pool:
    rows = list(pool.map(inspect, nics))
print(json.dumps({'host': 'root@90.90.93.184', 'hostname': socket.gethostname(),
                  'read_only': True, 'npu_work_launched': False,
                  'scope': 'current host NIC QoS; does not establish switch settings or failed worker traffic class',
                  'nics': rows}, separators=(',', ':')))
