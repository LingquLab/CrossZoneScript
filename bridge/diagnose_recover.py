"""Inspect this session and recover only a recently evidenced 403 outbox stall."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid

from recover_outbox import recover


def recent_failures(paths, since, now):
    http, retained = [], []
    for path in paths:
        if not path.is_file():
            continue
        with path.open('rb') as stream:
            stream.seek(max(0, path.stat().st_size - 2_000_000))
            lines = stream.read().decode('utf-8', errors='replace').splitlines()
        for line in lines:
            match = re.match(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) ', line)
            if not match:
                continue
            stamp = datetime.strptime(match[1], '%Y-%m-%d %H:%M:%S,%f').timestamp()
            if not max(since, now - 900) <= stamp <= now + 5:
                continue
            if 'method=POST' in line and 'route=messages' in line and 'status=403' in line:
                http.append(stamp)
            if 'Outbound messages retained for retry (HAPI HTTP 403)' in line:
                retained.append(stamp)
    return sorted(set(http)), sorted(set(retained))


def snapshot(root):
    with sqlite3.connect((root / 'bridge.sqlite3').as_uri() + '?mode=ro', uri=True, timeout=5) as db:
        pending = db.execute('SELECT id,created FROM outbox WHERE sent=0 ORDER BY rowid').fetchall()
        tasks = []
        for task in ('ep64-repeat-live-receipts', 'ep64-urma-repeat-failure',
                     'ep64-urma-repeat', 'ep64-urma-repeat-small'):
            rows = db.execute('SELECT iteration,state FROM tasks WHERE task_id=? ORDER BY iteration', (task,)).fetchall()
            tasks.append([task, rows])
    return pending, tasks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    args = json.loads(parser.parse_args().args_file.read_text())
    assert set(args) == {'session', 'recovery_id'}
    root = Path.cwd().resolve()
    assert str(uuid.UUID(args['session'])) == args['session'] == root.name
    assert root.parent.name == '.state'
    pending, tasks = snapshot(root)
    report = {'tasks': tasks, 'pending_outbox': len(pending), 'tests_started': False}
    logdir = root.parent.parent / '.cac'
    paths = [logdir / ('bridge-' + mode + '-' + args['session'] + '.log') for mode in ('run', 'open')]
    report['log_files_found'] = sum(p.is_file() for p in paths)
    now = time.time()
    http, retained = recent_failures(paths, pending[0][1] if pending else now, now)
    report.update(messages_403_count=len(http), retained_403_count=len(retained))
    evidence = (bool(pending) and now - pending[0][1] >= 60 and len(http) >= 2
                and len(retained) >= 2 and now - http[-1] <= 120
                and now - retained[-1] <= 120)
    if evidence:
        time.sleep(2)
        current, _ = snapshot(root)
        evidence = bool(current) and current[0] == pending[0]
    if evidence:
        report['action'] = recover(root, args['recovery_id'], args['session'])
    else:
        report['action'] = 'NO_MUTATION_403_STALL_NOT_CONFIRMED'
    print(json.dumps(report, separators=(',', ':')), flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'DIAGNOSTIC_FAILED', 'error_type': type(error).__name__, 'tests_started': False}))
        raise SystemExit(2)
