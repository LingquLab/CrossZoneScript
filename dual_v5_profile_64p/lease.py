"""Host lock, coordinator check, idle recheck, and supervisor ownership guard for 64P baseline/profile."""
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import select
import shlex
import sqlite3
import subprocess
import sys
import time

from measurement_finished import finished
from occupancy import inspect_devices
from ownership_guard import inspect_ownership

RUNTIME = Path(__file__).resolve().parent
ROOT = RUNTIME.parent


def container_evidence(container, run_id, node):
    source = '''import json, pathlib
folder = pathlib.Path(ROOT_VALUE) / 'results' / RUN_VALUE
p = folder / ('node' + NODE_VALUE + '-supervisor.json')
rows = []
for rank in range(int(NODE_VALUE) * 8, (int(NODE_VALUE) + 1) * 8):
    f = folder / ('rank' + format(rank, '04d') + '.json')
    if f.is_file():
        rows.append(json.loads(f.read_text()))
print(json.dumps(dict(supervisor=json.loads(p.read_text()) if p.is_file() else None, rows=rows)))
'''.replace('ROOT_VALUE', repr(str(ROOT))).replace('RUN_VALUE', repr(run_id)).replace('NODE_VALUE', repr(node))
    p = subprocess.run(['docker', 'exec', '-i', container, 'python3', '-B', '-'],
                       input=source, capture_output=True, text=True, timeout=12)
    assert p.returncode == 0, 'Cannot read task-owned container records'
    return json.loads(p.stdout)


def main():
    branch, bs, mode, run_id, node, master_addr, port, container, pod_kind = sys.argv[1:]
    assert branch in ('dual_v5', 'm128_v0') and bs == '256' and mode in ('baseline', 'profile')
    assert node in tuple(str(i) for i in range(8))
    assert all(c.isalnum() or c in '-_' for c in run_id) and 1024 < int(port) < 65536
    cmd = [
        'docker', 'exec', container, 'bash', '-c',
        '. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -B '
        + shlex.join([str(RUNTIME / 'launch.py'), branch, bs, mode, run_id, node, master_addr, port, pod_kind]),
    ]
    with open('/tmp/megamoe-eight-npu.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('LEASE_BUSY', flush=True)
            return 75
        database = Path('/tmp/mindie-npu-coordinator/v1/coordinator.sqlite3')
        if database.is_file():
            db = sqlite3.connect('file:' + str(database) + '?mode=ro', uri=True, timeout=3)
            terminal = {'released', 'cancelled', 'failed', 'expired', 'rejected', 'completed', 'succeeded'}
            active_tasks = any(row[0] not in terminal for row in db.execute('SELECT state FROM tasks'))
            active_holds = any(row[0] not in terminal for row in db.execute('SELECT state FROM holds'))
            now_ts = time.time()
            active_ports = False
            for prow in db.execute('SELECT * FROM ports').fetchall():
                pnum = int(prow[0]) if len(prow) > 0 and str(prow[0]).isdigit() else -1
                pts = float(prow[-1]) if len(prow) > 0 and isinstance(prow[-1], (int, float)) else now_ts
                if pnum == int(port) or (now_ts - pts) < 86400:
                    active_ports = True
                    break
                if pnum > 0:
                    chk = subprocess.run(['ss', '-tlnH', f'sport = :{pnum}'], capture_output=True, text=True, timeout=5)
                    if chk.returncode == 0 and (chk.stdout or '').strip():
                        active_ports = True
                        break
            db.close()
            if active_tasks or active_holds or active_ports:
                print('LEASE_COORDINATOR_RESERVED', flush=True)
                return 75
        status = inspect_devices()
        if not status['all_idle']:
            print('LEASE_OCCUPIED ' + json.dumps(status['counts']), flush=True)
            return 75
        c = json.loads(subprocess.check_output(['docker', 'inspect', '--format', '{{json .State}}', container], text=True))
        namespace = os.readlink(f"/proc/{c['Pid']}/ns/pid")
        print('LEASE_READY', flush=True)
        if not select.select([sys.stdin], [], [], 45)[0] or sys.stdin.readline().strip() != 'RUN':
            return 75
        output = ROOT / 'results' / run_id
        output.mkdir(parents=True, exist_ok=True)
        observed = []
        cached = None
        began = time.monotonic()
        complete = False
        with (output / f'host-node{node}.log').open('w') as log:
            proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
            while True:
                try:
                    proc.wait(timeout=5)
                    break
                except subprocess.TimeoutExpired:
                    pass
                reason = None
                try:
                    e = container_evidence(container, run_id, node)
                    complete = complete or finished(e['rows'], int(node), branch, int(bs))
                    if complete and time.monotonic() - began < 630:
                        continue
                    status = inspect_devices()
                    guard = inspect_ownership(status, e['supervisor'], namespace, RUNTIME, run_id, cached=cached)
                    cached = guard['supervisor_host_identity'] or cached
                    stamp = dict(observed_at_utc=datetime.now(timezone.utc).isoformat(), counts=status['counts'], **guard)
                    observed.append(stamp)
                    (output / f'host-node{node}-ownership-monitor.json').write_text(json.dumps(observed, indent=2))
                    if guard['unknown_pids'] or status['counts']['indeterminate']:
                        reason = 'unknown_occupancy_or_mapping'
                except Exception as exc:
                    reason = 'ownership_probe_failed_' + type(exc).__name__
                if time.monotonic() - began > 630:
                    reason = 'own_supervisor_timeout'
                if reason:
                    source = (
                        'import json, pathlib; p = pathlib.Path(' + repr(str(output / 'abort-request.json')) + '); '
                        'p.parent.mkdir(parents=True, exist_ok=True); '
                        'p.write_text(json.dumps(' + repr(dict(reason=reason, node=node)) + '))'
                    )
                    p = subprocess.run(['docker', 'exec', container, 'python3', '-c', source],
                                       capture_output=True, text=True, timeout=12)
                    assert p.returncode == 0, 'Failed to stop own run via supervisor'
                    proc.wait(timeout=40)
                    break
        print('RUN_EXIT ' + str(proc.returncode), flush=True)
        return proc.returncode


if __name__ == '__main__':
    raise SystemExit(main())
