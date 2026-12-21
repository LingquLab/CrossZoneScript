"""Bounded TCP-only recovery checks; never authenticate or upload."""
import argparse, datetime, json, socket, time
from pathlib import Path
p = argparse.ArgumentParser()
p.add_argument('--args-file', type=Path, required=True)
args = json.loads(p.parse_args().args_file.read_text())
assert args == {'delays_seconds': [120, 300, 600]}
host = 'csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com'
log = Path.cwd() / 'g64new-evidence' / 'tcp-recheck.jsonl'
log.parent.mkdir(exist_ok=True)
rows = []
for delay in args['delays_seconds']:
    remaining = delay
    while remaining:
        chunk = min(remaining, 30)
        time.sleep(chunk)
        remaining -= chunk
    row = {'utc': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'port': 30234, 'delay_seconds': delay}
    try:
        with socket.create_connection((host, 30234), timeout=5):
            row['tcp'] = 'reachable'
    except OSError as exc:
        row.update(tcp='unreachable', error_type=type(exc).__name__, error_code=exc.errno)
    rows.append(row)
    with log.open('a', encoding='utf-8') as f:
        f.write(json.dumps(row) + '\n')
    if row['tcp'] == 'reachable':
        break
print(json.dumps({'checks': rows, 'ssh_executed': False, 'evidence': str(log)}))
