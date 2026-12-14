"""One prepared m128 BS256 run with CPU workers ready before resource waiting."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import select
import shlex
import subprocess
import time

import controller

ROOT = Path(__file__).parent
WAIT_SECONDS = 1800


def send(proc, message):
    proc.stdin.write(message + '\n')
    proc.stdin.flush()


def line(proc, timeout):
    if not select.select([proc.stdout], [], [], timeout)[0]:
        raise TimeoutError('Prestart lease response timed out')
    value = proc.stdout.readline().strip()
    assert value, 'Prestart lease exited before response'
    return value


def wait_lease(proc):
    # communicate() closes stdin; leases need that channel to remain open while running.
    proc.wait(timeout=675)
    stdout, stderr = proc.communicate(timeout=10)
    return dict(exit_code=proc.returncode, stdout_tail=stdout[-200:], stderr_tail=stderr[-500:])


def cleanup():
    code = '''import pathlib,json
root=pathlib.Path(ROOT_VALUE);active=[]
for path in pathlib.Path('/proc').iterdir():
 if not path.name.isdecimal():continue
 try:
  argv=(path/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if any(str(root/name) in argv for name in ['worker.py','launch.py','lease.py']):active.append(int(path.name))
 except OSError:pass
print(json.dumps(dict(active_task_processes=active)))
'''.replace('ROOT_VALUE', repr(str(ROOT)))
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda host: dict(host=host, **controller.ssh(host, code, 25)), controller.HOSTS))
    assert all(not row['active_task_processes'] for row in rows), 'Own prestart processes still active'
    return rows


def acquire(clients, state, save):
    began = time.monotonic()
    polls = []
    while True:
        assert all(proc.poll() is None for proc in clients), 'CPU worker lease exited before resource grant'
        snapshot = controller.occupancy()
        polls.append(dict(observed_at_utc=datetime.now(timezone.utc).isoformat(),
                          summary=snapshot['summary'], partial_ownership=snapshot.get('partial_ownership', [])))
        (ROOT / 'resource-polls.json').write_text(json.dumps(polls, indent=2))
        state['resource_poll_count'] = len(polls)
        save()
        if time.monotonic() - began >= WAIT_SECONDS:
            raise TimeoutError('Did not acquire all eight idle hosts within 1800 seconds')
        if snapshot['safe_to_use']:
            for proc in clients:
                send(proc, 'TRY')
            with ThreadPoolExecutor(max_workers=8) as pool:
                markers = list(pool.map(lambda proc: line(proc, 30), clients))
            state['lease_markers'] = markers
            save()
            if markers == ['LEASE_READY'] * 8:
                state['run_signal_at_utc'] = datetime.now(timezone.utc).isoformat()
                for proc in clients:
                    send(proc, 'RUN')
                return
            for proc, marker in zip(clients, markers):
                assert marker in {'LEASE_READY', 'LEASE_BUSY', 'LEASE_OCCUPIED', 'LEASE_COORDINATOR_RESERVED'}, marker
                if marker == 'LEASE_READY':
                    send(proc, 'RELEASE')
            for proc, marker in zip(clients, markers):
                if marker == 'LEASE_READY':
                    assert line(proc, 10) == 'RELEASED'
        time.sleep(min(10, max(0, WAIT_SECONDS - (time.monotonic() - began))))


def main():
    with open('/tmp/podc-m128-environment-smoke-948612e9.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        receipt = ROOT / 'prestart-once-receipt.json'
        assert not receipt.exists(), 'Prestart authorization already used; inspect state before retry'
        deployment = json.loads((ROOT / 'offline-state.json').read_text())
        assert deployment['pass_'] and deployment['commit'] == '409f609c672d16b368ea97001daa91b7e8c94012'
        cleanup()
        run = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-m128-bs256-prestarted'
        state = dict(stage='prestarting_cpu_workers', pass_=False, run_id=run, world=64, bs=256,
                     commit=deployment['commit'], source_modified=False, runtime_jit_compilation=False,
                     dispatch_urma=False, combine_urma=True, combine_version='v0', warmups=50, iterations=50,
                     resource_wait_timeout_seconds=1800, resource_poll_interval_seconds=10,
                     offline_verified_hosts=deployment['nodes'])
        with receipt.open('x') as handle:
            json.dump(dict(run_id=run), handle)
        def save():
            state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
            payload = json.dumps(state, indent=2)
            (ROOT / (run + '-state.json')).write_text(payload)
            (ROOT / 'prestart-state.json').write_text(payload)
        clients = []
        save()
        try:
            for node, host in enumerate(controller.HOSTS):
                command = shlex.join(['python3', '-B', str(ROOT / 'lease.py'), 'm128', '256', 'baseline', run, str(node), '37913'])
                clients.append(subprocess.Popen(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no',
                    '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
                    'root@' + host, command], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
            with ThreadPoolExecutor(max_workers=8) as pool:
                markers = list(pool.map(lambda proc: line(proc, 270), clients))
            assert markers == ['CPU_READY'] * 8, 'Not all 64 workers ready without NPU initialization'
            state.update(stage='waiting_resources', cpu_ready_rank_count=64,
                         cpu_ready_at_utc=datetime.now(timezone.utc).isoformat())
            save()
            acquire(clients, state, save)
            state.update(stage='running', test_started=True)
            save()
            with ThreadPoolExecutor(max_workers=8) as pool:
                exits = list(pool.map(wait_lease, clients))
            state['lease_exits'] = exits
            with ThreadPoolExecutor(max_workers=8) as pool:
                nodes = list(pool.map(lambda item: controller.collect(item[1], item[0], run), enumerate(controller.HOSTS)))
            records = ROOT / (run + '-records.json')
            records.write_text(json.dumps(nodes, indent=2))
            state['rank_records'] = str(records)
            state['rank_count'] = sum(len(node['rows']) for node in nodes)
            state['aborts'] = [dict(host=host, abort=node['abort_request']) for host, node in zip(controller.HOSTS, nodes) if node.get('abort_request')]
            state['failed_ranks'] = [dict(rank=row['rank'], stage=row['stage'], error_type=row.get('error_type'),
                error=(row.get('error') or '')[-900:]) for node in nodes for row in node['rows'] if not row.get('pass_')][:4]
            assert all(item['exit_code'] == 0 for item in exits), 'Worker failure; retained logs, records and ownership evidence'
            result = controller.summarize([row for node in nodes for row in node['rows']], 'm128', 256, 'baseline')
            result.pop('round_max_us', None)
            state.update(stage='prestart_case_passed', pass_=True, case=result)
        except Exception as exc:
            state.update(stage='prestart_case_failed_or_incomplete', pass_=False,
                         error_type=type(exc).__name__, error=str(exc)[-1400:])
        finally:
            for proc in clients:
                if proc.poll() is None:
                    try:
                        send(proc, 'STOP')
                    except (BrokenPipeError, OSError, ValueError):
                        pass
            def close(proc):
                if proc.poll() is None:
                    proc.communicate(timeout=60)
            try:
                with ThreadPoolExecutor(max_workers=8) as pool:
                    list(pool.map(close, clients))
                state['cleanup'] = cleanup()
                snapshot = controller.occupancy()
                state['postflight'] = dict(summary=snapshot['summary'], resources_reserved=False)
            except Exception as exc:
                state.update(stage='cleanup_unconfirmed', pass_=False, cleanup_error=str(exc)[-800:])
            save()
        print(json.dumps(state))
        return 0 if state['pass_'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
