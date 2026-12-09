"""Read-only RoCE network and NPU occupancy snapshot."""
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

def proc(args, timeout=12):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return {'rc': p.returncode, 'out': p.stdout[:40000]}
    except subprocess.TimeoutExpired:
        return {'rc': 124, 'out': ''}

def device(i):
    p = proc(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(i)])
    return {'id': i, 'rc': p['rc'], 'pids': sorted(set(re.findall(r'Process id\s*:\s*(\d+)', p['out'])))}

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
    occupancy = list(pool.map(device, range(16)))
gids = []
for port in sorted(pathlib.Path('/sys/class/infiniband').glob('*/ports/1')):
    row = {'device': port.parents[1].name}
    for i in range(4):
        try:
            value = (port / 'gids' / str(i)).read_text().strip()
            ndev = (port / 'gid_attrs' / 'ndevs' / str(i))
            try:
                iface = ndev.read_text().strip()
            except OSError:
                iface = None
            row[str(i)] = {'gid': value, 'interface': iface}
        except OSError:
            row[str(i)] = None
    gids.append(row)
links = proc(['rdma', 'link', 'show'])
addresses = proc(['ip', '-j', 'address', 'show'])
try:
    addr = json.loads(addresses['out'])
    addr = [{'name': x['ifname'], 'state': x.get('operstate'),
             'mtu': x.get('mtu'), 'inet': [a.get('local') for a in x.get('addr_info', [])
                                         if a.get('family') in ('inet', 'inet6')]}
            for x in addr if x['ifname'].startswith(('ens10', 'enP1s10'))]
except ValueError:
    addr = []
print(json.dumps({'occupancy': occupancy, 'gids': gids[:8],
                  'links': links, 'addresses': addr}, separators=(',', ':')))
'''


def inspect(host):
    p = subprocess.run([*find_ssh(host), 'python3 -'], input=REMOTE,
                       capture_output=True, text=True, timeout=90)
    if p.returncode:
        return {'host': host, 'rc': p.returncode, 'error': p.stderr[-300:]}
    return {'host': host, **json.loads(p.stdout)}


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    result = list(pool.map(inspect, ['90.90.93.81', '90.90.93.184']))
print(json.dumps({'read_only': True, 'hosts': result}, separators=(',', ':')))
