"""Jump-host 64P scheduler: polls all 128P (20-min window), selects C64 or B32+C32, runs BS256."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import hashlib
import itertools
import json
from pathlib import Path
import select
import shlex
import statistics
import subprocess
import sys
import time

RUNTIME = Path(__file__).resolve().parent
ROOT = RUNTIME.parent
COMMITS = {
    'm128_v0': '409f609c672d16b368ea97001daa91b7e8c94012',
    'dual_v5': '7e9a9c3ddecabe36d62d71e38733820bd808ba03',
}
WAIT_TIMEOUT_SECONDS = 1200
POLL_INTERVAL_SECONDS = 10


def ssh_json(host, source, timeout=30):
    p = subprocess.run(
        ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
         'root@' + host, 'python3 -B -'],
        input=source, capture_output=True, text=True, timeout=timeout,
    )
    assert p.returncode == 0, f'ssh {host} failed: {(p.stderr or "")[-700:]}'
    return json.loads(p.stdout)


def poll_all_128p():
    p = subprocess.run(['timeout', '45', '/home/hzy/check-npu-status.sh'],
                       capture_output=True, text=True, timeout=50)
    assert p.returncode in (0, 1, 3), f'check-npu-status.sh failed rc={p.returncode}: {(p.stderr or "")[-400:]}'
    snap = json.loads(p.stdout)
    assert snap['summary']['devices'] == 128
    idle_hosts = set(snap.get('idle_whole_hosts', []))
    pod_idle = {
        pod: {'idle': info['idle'], 'total': info['hosts'] * 8, 'idle_hosts': len(info['idle_hosts'])}
        for pod, info in snap.get('pod_summary', {}).items()
    }
    return snap, idle_hosts, pod_idle


def pick_64p_placement(prepared_groups, idle_hosts):
    # Priority 1: full Pod-C 64P (C32-57-58-59-60 + C32-61-62-63-64)
    if 'C32-57-58-59-60' in prepared_groups and 'C32-61-62-63-64' in prepared_groups:
        c64 = prepared_groups['C32-57-58-59-60'] + prepared_groups['C32-61-62-63-64']
        if set(c64) <= idle_hosts:
            return ['C32-57-58-59-60', 'C32-61-62-63-64'], c64
    # Priority 2: B32 (group 0) + any idle C32 (group 1), strictly 32P per Pod
    if 'B32' in prepared_groups and set(prepared_groups['B32']) <= idle_hosts:
        for name, chosts in prepared_groups.items():
            if name.startswith('C32-') and set(chosts) <= idle_hosts:
                return ['B32', name], list(prepared_groups['B32']) + list(chosts)
    return None, None


def pick_free_port(master_host):
    code = (
        'import json, socket\n'
        'for port in range(35840, 35920):\n'
        '    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n'
        '    try:\n'
        '        s.bind(("0.0.0.0", port))\n'
        '        s.close()\n'
        '        print(json.dumps({"port": port}))\n'
        '        raise SystemExit(0)\n'
        '    except OSError:\n'
        '        s.close()\n'
        'raise SystemExit(1)\n'
    )
    return int(ssh_json(master_host, code, timeout=15)['port'])


def acquire_64p(branch, prepared_groups, containers, pod_kind, run_id, state, save):
    started = time.monotonic()
    polls = []
    while True:
        snap, idle_hosts, pod_idle = poll_all_128p()
        polls.append(dict(
            observed_at_utc=datetime.now(timezone.utc).isoformat(),
            summary=snap['summary'],
            pod_idle=pod_idle,
        ))
        (ROOT / f'{branch}-resource-polls.json').write_text(json.dumps(polls, indent=2))
        groups, hosts = pick_64p_placement(prepared_groups, idle_hosts)
        if groups is not None:
            master_addr = hosts[0]
            port = str(pick_free_port(master_addr))
            clients = []
            for node, host in enumerate(hosts):
                remote = shlex.join([
                    'python3', '-B', str(RUNTIME / 'lease.py'),
                    branch, '256', 'baseline', run_id, str(node),
                    master_addr, port, containers[host], pod_kind[host],
                ])
                clients.append(subprocess.Popen(
                    ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                     'root@' + host, remote],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                ))

            def read_marker(proc):
                return proc.stdout.readline().strip() if select.select([proc.stdout], [], [], 35)[0] else 'LEASE_TIMEOUT'

            with ThreadPoolExecutor(max_workers=8) as pool:
                markers = list(pool.map(read_marker, clients))
            (ROOT / f'{branch}-last-lease-markers.json').write_text(json.dumps(dict(groups=groups, hosts=hosts, markers=markers)))
            if markers == ['LEASE_READY'] * 8:
                for proc in clients:
                    proc.stdin.write('RUN\n')
                    proc.stdin.flush()
                state.update(selected_groups=groups, selected_hosts=hosts, master_port=int(port))
                save()
                return groups, hosts, clients, polls

            for proc, marker in zip(clients, markers):
                if marker == 'LEASE_READY':
                    try:
                        proc.stdin.write('ABORT\n')
                        proc.stdin.flush()
                    except BrokenPipeError:
                        pass
            for proc in clients:
                try:
                    proc.communicate(timeout=45)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.communicate(timeout=10)

        elapsed = time.monotonic() - started
        state['resource_wait_used_seconds'] = round(elapsed, 1)
        state['last_pod_idle'] = pod_idle
        save()
        if elapsed >= WAIT_TIMEOUT_SECONDS:
            raise RuntimeError(f'No prepared 64P (C64 or B32+C32) became idle within {WAIT_TIMEOUT_SECONDS}s; last_pod_idle={pod_idle}')
        time.sleep(min(POLL_INTERVAL_SECONDS, max(0.0, WAIT_TIMEOUT_SECONDS - elapsed)))


def collect_node(host, node, run_id, container):
    probe = '''import json, pathlib
root = pathlib.Path(ROOT_VALUE)
folder = root / 'results' / RUN_VALUE
rows = []
for rank in range(NODE_VALUE * 8, (NODE_VALUE + 1) * 8):
    p = folder / f'rank{rank:04d}.json'
    if p.is_file():
        rows.append(json.loads(p.read_text()))
p = folder / ('node' + str(NODE_VALUE) + '-worker.log')
errors = []
if p.is_file():
    for line in p.read_text(errors='replace').splitlines():
        if any(k in line for k in ['Error:', 'error:', 'AssertionError', 'compilation disabled', 'Exception']):
            errors.append(line[-400:])
            if len(errors) >= 5:
                break
print(json.dumps(dict(rows=rows, errors=errors, log=str(p))))
'''.replace('ROOT_VALUE', repr(str(ROOT))).replace('RUN_VALUE', repr(run_id)).replace('NODE_VALUE', str(node))
    wrapper = (
        'import subprocess, sys\n'
        'p = subprocess.run(["docker", "exec", "-i", ' + repr(container) + ', "python3", "-B", "-"], '
        'input=' + repr(probe) + ', capture_output=True, text=True, timeout=30)\n'
        'sys.stdout.write(p.stdout)\n'
        'raise SystemExit(p.returncode)\n'
    )
    return ssh_json(host, wrapper, timeout=45)


def stats(values):
    ordered = sorted(values)
    pos = 0.95 * (len(values) - 1)
    idx = int(pos)
    p95 = ordered[idx] + (ordered[min(idx + 1, len(values) - 1)] - ordered[idx]) * (pos - idx)
    return dict(
        mean_us=round(statistics.mean(values), 3),
        median_us=round(statistics.median(values), 3),
        p95_us=round(p95, 3),
        min_us=round(min(values), 3),
        max_us=round(max(values), 3),
    )


def summarize(branch, rows):
    expected_commit = COMMITS[branch]
    assert len(rows) == 64 and {r['rank'] for r in rows} == set(range(64)), f'Incomplete ranks: {len(rows)}'
    assert all(
        r.get('pass_') and r.get('world') == 64 and r.get('commit') == expected_commit
        and r.get('output_verified_after_measurement') for r in rows
    ), 'Not all 64 ranks passed validation'
    rows = sorted(rows, key=lambda r: r['rank'])
    refs = [s['reference_cycle'] for s in rows[0]['clock_samples']]
    assert len(refs) == 50 and all([s['reference_cycle'] for s in r['clock_samples']] == refs for r in rows)
    assert all(len(r['durations_us']) == 50 and r['verified_aligned_launches'] == 106 for r in rows)
    rounds = [max(r['durations_us'][i] for r in rows) for i in range(50)]
    m = stats(rounds)
    return dict(
        branch=branch,
        commit=expected_commit,
        world=64,
        bs=256,
        union_sync='v5' if branch == 'dual_v5' else None,
        dispatch_urma=False,
        combine_urma=True,
        validated_rank_count=64,
        correctness=dict(rounds=3, finite_output='PASS', repeated_output='PASS', mte_reference='PASS', expert_counts='PASS'),
        metrics=m,
        aggregate_tokens_per_second=round(64 * 256 / (statistics.mean(rounds) / 1e6), 2),
        clock_alignment=dict(
            status='PASS',
            measured_rounds=50,
            aligned_launches_per_rank=106,
            lead_us=200000,
            max_release_skew_us=round(max(r['max_measured_release_skew_us'] for r in rows), 3),
            max_calibration_error_bound_us=round(max(r['max_calibration_error_bound_us'] for r in rows), 3),
        ),
    )


def main():
    branch = sys.argv[1]
    assert branch in COMMITS
    once_tag = sys.argv[2] if len(sys.argv) > 2 else 'r1'
    with open(f'/tmp/bs256-campaign-64p-{branch}.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        offline = json.loads((ROOT / 'offline-state.json').read_text())
        assert offline['pass_'] and offline['commits'][branch] == COMMITS[branch] and offline['world'] == 64
        for name, digest in offline['runtime_hashes'].items():
            assert hashlib.sha256((RUNTIME / name).read_bytes()).hexdigest() == digest, f'Runtime hash changed: {name}'

        run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + f'-{branch}-64p-bs256-{once_tag}'
        with (ROOT / f'once-{branch}-{once_tag}.json').open('x') as f:
            json.dump(dict(started_at_utc=datetime.now(timezone.utc).isoformat(), run_id=run_id, branch=branch, bs=256, world=64), f)

        state = dict(
            stage='waiting_resources',
            pass_=False,
            branch=branch,
            commit=COMMITS[branch],
            world=64,
            bs=256,
            run_id=run_id,
            runtime_jit_compilation=False,
            source_modified=False,
            resource_wait_timeout_seconds=WAIT_TIMEOUT_SECONDS,
            resource_poll_interval_seconds=POLL_INTERVAL_SECONDS,
            resource_wait_used_seconds=0.0,
        )

        def save():
            state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
            tmp = ROOT / f'benchmark-state-{branch}.tmp'
            tmp.write_text(json.dumps(state, indent=2))
            tmp.replace(ROOT / f'benchmark-state-{branch}.json')

        save()
        try:
            groups, hosts, clients, polls = acquire_64p(
                branch, offline['prepared_groups'], offline['containers'], offline['pod_kind'], run_id, state, save
            )
            state.update(stage='benchmark_running', test_started=True, resource_poll_count=len(polls))
            save()

            def wait_client(proc):
                out, err = proc.communicate(timeout=675)
                return dict(exit_code=proc.returncode, markers=out.splitlines()[-2:], diagnostics=err.splitlines()[-2:])

            with ThreadPoolExecutor(max_workers=8) as pool:
                exits = list(pool.map(wait_client, clients))
            with ThreadPoolExecutor(max_workers=8) as pool:
                nodes = list(pool.map(
                    lambda item: collect_node(item[1], item[0], run_id, offline['containers'][item[1]]),
                    enumerate(hosts),
                ))
            (ROOT / f'{run_id}-records.json').write_text(json.dumps(nodes))
            state['exits'] = exits
            state['node_errors'] = [n['errors'] for n in nodes if n['errors']]
            rows = [row for node in nodes for row in node['rows']]
            assert all(e['exit_code'] == 0 for e in exits), f'Worker failure: exits={exits}, errors={state["node_errors"]}'
            result = summarize(branch, rows)
            state.update(stage='benchmark_complete', pass_=True, result=result)
        except Exception as exc:
            state.update(stage='benchmark_failed_or_incomplete', error_type=type(exc).__name__, error=str(exc)[-1400:])

        try:
            _, _, pod_idle = poll_all_128p()
            state['postflight_pod_idle'] = pod_idle
        except Exception as exc:
            state['postflight_error'] = str(exc)[-300:]

        save()
        print(json.dumps(state))
        return 0 if state['pass_'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
