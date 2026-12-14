"""Preload CPU workers, then use the existing resource and ownership gates."""
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import select
import shlex
import signal
import sqlite3
import subprocess
import sys
import time

from measurement_finished import finished
from occupancy import inspect_devices
from ownership_guard import inspect_ownership

ROOT = Path(__file__).parent


def container(code, timeout=12):
    result = subprocess.run(['docker', 'exec', '-i', 'deepep_test', 'python3', '-B', '-'],
                            input=code, capture_output=True, text=True, timeout=timeout)
    assert result.returncode == 0, 'Container evidence query failed: ' + result.stderr[-500:]
    return json.loads(result.stdout)


def evidence(run, node):
    code = '''import json,pathlib
folder=pathlib.Path(ROOT_VALUE)/'results'/RUN_VALUE
def read(name):
 p=folder/name
 return json.loads(p.read_text()) if p.is_file() else None
print(json.dumps(dict(supervisor=read('node'+str(NODE_VALUE)+'-supervisor.json'),
 ready=[read(f'rank{r:04d}-cpu-ready.json') for r in range(NODE_VALUE*8,(NODE_VALUE+1)*8)],
 rows=[row for r in range(NODE_VALUE*8,(NODE_VALUE+1)*8) if (row:=read(f'rank{r:04d}.json')) is not None])))
'''.replace('ROOT_VALUE', repr(str(ROOT))).replace('RUN_VALUE', repr(run)).replace('NODE_VALUE', str(node))
    return container(code)


def mark(run, name, value):
    code = '''import json,pathlib
folder=pathlib.Path(ROOT_VALUE)/'results'/RUN_VALUE;folder.mkdir(parents=True,exist_ok=True)
path=folder/NAME_VALUE;temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(VALUE));temporary.replace(path)
print('{}')
'''.replace('ROOT_VALUE', repr(str(ROOT))).replace('RUN_VALUE', repr(run)).replace('NAME_VALUE', repr(name)).replace('VALUE', repr(value))
    container(code)


def coordinator_available():
    database = Path('/tmp/mindie-npu-coordinator/v1/coordinator.sqlite3')
    if not database.is_file():
        return True
    db = sqlite3.connect('file:' + str(database) + '?mode=ro', uri=True, timeout=3)
    try:
        terminal = {'released', 'cancelled', 'failed', 'expired', 'rejected', 'completed', 'succeeded'}
        return (all(row[0] in terminal for table in ['tasks', 'holds'] for row in db.execute('SELECT state FROM ' + table))
                and db.execute('SELECT COUNT(*) FROM ports').fetchone()[0] == 0)
    finally:
        db.close()


def command(timeout):
    if not select.select([sys.stdin], [], [], timeout)[0]:
        return None
    line = sys.stdin.readline()
    if not line:
        raise RuntimeError('Controller disconnected; stop own prestarted workers')
    return line.strip()


def monitor(proc, run, node, namespace):
    output = ROOT / 'results' / run
    samples = []
    cached = None
    began = time.monotonic()
    complete = False
    while proc.poll() is None:
        if command(0) == 'STOP':
            mark(run, 'abort-request.json', dict(reason='controller_stop', node=str(node)))
            return proc.wait(timeout=40)
        try:
            proc.wait(timeout=5)
            break
        except subprocess.TimeoutExpired:
            pass
        reason = None
        try:
            data = evidence(run, node)
            complete = complete or finished(data['rows'], node, 'm128', 256)
            if complete and time.monotonic() - began < 630:
                continue
            status = inspect_devices()
            guard = inspect_ownership(status, data['supervisor'], namespace, ROOT, run, cached=cached)
            cached = guard['supervisor_host_identity'] or cached
            samples.append(dict(observed_at_utc=datetime.now(timezone.utc).isoformat(), counts=status['counts'], **guard))
            (output / f'host-node{node}-ownership-monitor.json').write_text(json.dumps(samples, indent=2))
            if guard['unknown_pids'] or status['counts']['indeterminate']:
                reason = 'unknown_occupancy_or_mapping'
        except Exception as exc:
            reason = 'ownership_probe_failed_' + type(exc).__name__
        if time.monotonic() - began > 630:
            reason = 'own_supervisor_timeout'
        if reason:
            mark(run, 'abort-request.json', dict(reason=reason, node=str(node)))
            return proc.wait(timeout=40)
    return proc.returncode


def main():
    branch, bs, mode, run, node_text, port = sys.argv[1:]
    assert (branch, bs, mode) == ('m128', '256', 'baseline')
    assert all(c.isalnum() or c in '-_' for c in run)
    node = int(node_text)
    assert 0 <= node < 8 and 1024 < int(port) < 65536
    output = ROOT / 'results' / run
    output.mkdir(parents=True, exist_ok=True)
    status = json.loads(subprocess.check_output(['docker', 'inspect', '--format', '{{json .State}}', 'deepep_test'], text=True))
    assert status['Running']
    namespace = (Path('/proc') / str(status['Pid']) / 'ns/pid').readlink().as_posix()
    launch = '. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -B ' + shlex.join([
        str(ROOT / 'launch.py'), branch, bs, mode, run, node_text, port])
    def interrupted(*unused):
        raise RuntimeError('Lease interrupted')
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    with (output / f'host-node{node}.log').open('w') as log:
        proc = subprocess.Popen(['docker', 'exec', 'deepep_test', 'bash', '-c', launch], stdout=log, stderr=subprocess.STDOUT)
        try:
            began = time.monotonic()
            while True:
                assert proc.poll() is None, 'Prestarted launcher exited before CPU readiness'
                data = evidence(run, node)
                rows = data['ready']
                if all(rows):
                    assert {r['rank'] for r in rows} == set(range(node * 8, (node + 1) * 8))
                    assert all(r['run_id'] == run and r['npu_initialized'] is False for r in rows)
                    (output / f'host-node{node}-cpu-ready.json').write_text(json.dumps(rows, indent=2))
                    print('CPU_READY', flush=True)
                    break
                assert time.monotonic() - began < 240, 'CPU preparation timed out'
                if command(.25) == 'STOP':
                    return 75
            with open('/tmp/megamoe-eight-npu.lock', 'a') as lock:
                while True:
                    assert proc.poll() is None, 'Prestarted launcher exited while waiting'
                    assert time.monotonic() - began < 2400, 'CPU-ready lease timed out'
                    message = command(5)
                    if message is None:
                        continue
                    if message == 'STOP':
                        return 75
                    assert message == 'TRY', 'Unexpected controller command'
                    acquired = False
                    try:
                        try:
                            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            acquired = True
                        except BlockingIOError:
                            print('LEASE_BUSY', flush=True)
                            continue
                        if not coordinator_available():
                            print('LEASE_COORDINATOR_RESERVED', flush=True)
                            continue
                        if not inspect_devices()['all_idle']:
                            print('LEASE_OCCUPIED', flush=True)
                            continue
                        print('LEASE_READY', flush=True)
                        message = command(40)
                        if message == 'RELEASE':
                            print('RELEASED', flush=True)
                            continue
                        assert message == 'RUN', 'Start permission missing'
                        mark(run, f'node{node}-start.json', dict(run_id=run, node=node,
                             resource_gate_passed=True, released_at_utc=datetime.now(timezone.utc).isoformat()))
                        code = monitor(proc, run, node, namespace)
                        print('RUN_EXIT ' + str(code), flush=True)
                        return code
                    finally:
                        if acquired:
                            fcntl.flock(lock, fcntl.LOCK_UN)
        finally:
            if proc.poll() is None:
                mark(run, 'abort-request.json', dict(reason='prestart_cleanup', node=str(node)))
                proc.wait(timeout=40)


if __name__ == '__main__':
    raise SystemExit(main())
