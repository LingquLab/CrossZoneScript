"""Bounded TCP-only recovery checks; never authenticate or upload."""
import argparse, datetime, json, socket, time
from pathlib import Path
from settings import load_request, entry_parts, evidence_dir
args, config = load_request()
host, user, port = entry_parts(config)
assert args.get('delays_seconds') == [120, 300, 600]
log = evidence_dir(config) / 'tcp-recheck.jsonl'
log.parent.mkdir(parents=True, exist_ok=True)
rows = []
for delay in args['delays_seconds']:
    remaining = delay
    while remaining:
        chunk = min(remaining, 30)
        time.sleep(chunk)
        remaining -= chunk
    row = {'utc': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'port': port, 'delay_seconds': delay}
    try:
        with socket.create_connection((host, port), timeout=5):
            row['tcp'] = 'reachable'
    except OSError as exc:
        row.update(tcp='unreachable', error_type=type(exc).__name__, error_code=exc.errno)
    rows.append(row)
    with log.open('a', encoding='utf-8') as f:
        f.write(json.dumps(row) + '\n')
    if row['tcp'] == 'reachable':
        break
print(json.dumps({'checks': rows, 'ssh_executed': False, 'evidence': str(log)}))
