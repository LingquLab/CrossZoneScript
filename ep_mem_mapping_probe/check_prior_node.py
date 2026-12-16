"""Inspect only old test ownership and the prepared layout deployment."""
import json
from pathlib import Path
import subprocess
import sys

node = int(sys.argv[1])


def tick(pid):
    try:
        return Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()[19]
    except (OSError, IndexError):
        return None


owned = []
for p in Path('/proc').iterdir():
    if not p.name.isdigit():
        continue
    try:
        values = dict(part.split(b'=', 1) for part in (p / 'environ').read_bytes().split(b'\0') if b'=' in part)
    except OSError:
        continue
    for version in (1, 2):
        run_id = 'ep32-4abdd6b8-urma-v%d' % version
        root = '/dev/shm/ep32-urmaprobe-4abdd6b8-v%d-node%d' % (version, node)
        if values.get(b'TILEXR_TEST_RUN_ID') == run_id.encode() and values.get(b'MEGAMOE_TEST_ROOT') == root.encode():
            owned.append(dict(pid=int(p.name), version=version, start_tick=tick(int(p.name))))
supervisors = []
for version in (1, 2):
    control = Path('/dev/shm/ep32-control-4abdd6b8-urma-v%d-node%d' % (version, node))
    receipt = control / 'launch.json'
    if not receipt.exists():
        continue
    launch = json.loads(receipt.read_text())
    current = tick(launch['pid'])
    alive = current is not None and (launch.get('start_tick') is None or current == launch['start_tick'])
    log = control / 'supervisor.log'
    supervisors.append(dict(version=version, alive=alive,
        tail=[line[:450] for line in log.read_text(errors='replace').splitlines()[-12:]] if log.exists() else []))
layout = None
if node in (0, 1):
    code = '''import json
from pathlib import Path
root=Path('/dev/shm/ep-mapping-4abdd6b8-v1-nodeNODE')
record=json.loads((root/'prepare.json').read_text())
print(json.dumps(dict(status=record['status'],build_exit=record['build_exit'],revision=record['revision'],
 state_exists=(root/'mapping-run-v1-state.json').exists(),output_exists=(root/'mapping-run-v1').exists())))
'''.replace('NODE', str(node))
    r = subprocess.run(['docker','exec','-i','deepep_test','/usr/local/python3.12.13/bin/python3','-'],
                       input=code, capture_output=True, text=True, timeout=15)
    assert r.returncode == 0, 'Cannot inspect prepared layout on node ' + str(node)
    layout = json.loads(r.stdout)
print(json.dumps(dict(node=node, owned=owned, supervisors=supervisors, layout=layout)))
