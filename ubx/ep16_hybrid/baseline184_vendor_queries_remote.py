"""Inspect only vendor tool help, relevant symbol names and named QoS sysfs attributes."""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess

assert socket.gethostname() == 'root-184'
root = Path('/root/ubx-ep16-urma-ccfe74629aad/bs512-full-rdma31.5-6/driver-static-audit')
related = re.compile(r'query|show|stat|counter|retry|rto|qos|pfc|help|usage|qpc|tclass', re.I)
result = {'hostname': socket.gethostname(), 'host': 'root@90.90.93.184', 'read_only': True,
          'npu_work_launched': False, 'tools': [], 'sysfs': [],
          'scope': 'help and current host settings; no switch state or failed worker traffic class inferred'}
for name in ('hiroce5', 'hinicadm'):
    candidates = [Path(p) for p in (shutil.which(name), '/usr/sbin/' + name,
        '/usr/bin/' + name, '/usr/local/bin/' + name,
        '/usr/local/Ascend/driver/tools/' + name,
        '/usr/local/Ascend/driver/tools/' + name + '/' + name) if p]
    paths = {p.resolve() for p in candidates if p.is_file() and os.access(p, os.X_OK)}
    row = {'name': name, 'found': bool(paths)}
    if paths:
        assert len(paths) == 1, 'ambiguous vendor tool path'
        path = paths.pop()
        row['path'] = str(path)
        try:
            completed = subprocess.run([str(path), '--help'], capture_output=True, text=True, timeout=10)
            text = completed.stdout + completed.stderr
            assert len(text.encode()) < 512 * 1024
            (root / (name + '-help.txt')).write_text(text)
            row.update(exit_code=completed.returncode,
                       relevant_lines=[line.strip()[:180] for line in text.splitlines() if related.search(line)][:24])
        except subprocess.TimeoutExpired:
            row['timed_out'] = True
    result['tools'].append(row)
symbols = []
for line in (root / 'symbols.txt').read_text().splitlines():
    name = line.split()[0] if line.split() else ''
    if related.search(name) and re.search('retry|rto|tclass|pfc|qos|stat', name, re.I):
        symbols.append(name)
result['relevant_symbols'] = symbols[:64]
attribute = re.compile(r'(?:global_)?tclass|traffic_class|tc_mode|pfc(?:_enable|_state)?|dcb|qos|cos_map|prio_map|retry|ack_timeout|min_rto|rto', re.I)
for directory in (Path('/sys/class/infiniband/hrn5_0').resolve(),
                  Path('/sys/class/net/ens100f0').resolve()):
    pending = [(directory, 0)]
    inspected = 0
    while pending:
        current, depth = pending.pop(0)
        for path in sorted(current.iterdir()):
            inspected += 1
            assert inspected < 1024, 'sysfs query exceeded bounded scope'
            if path.is_symlink():
                continue
            if path.is_dir():
                if depth < 2 and re.fullmatch(r'ports|1|roce\w*|cc|tclass|qos|pfc|dcb|traffic\w*|prio\w*', path.name):
                    pending.append((path, depth + 1))
                continue
            if not attribute.fullmatch(path.name):
                continue
            row = {'path': str(path)}
            try:
                with path.open() as stream:
                    value = stream.read(2049)
                row['value'] = value.strip() if len(value) <= 2048 else 'value exceeds query limit'
            except OSError as exc:
                row['errno'] = exc.errno
            result['sysfs'].append(row)
            assert len(result['sysfs']) <= 32
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) < 20000
(root / 'vendor-query-summary.json').write_text(output)
print(output)
