"""Jump-host 64P V5 vs V0 performance + Rank0-only profiling controller."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import hashlib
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
    'dual_v5': '7e9a9c3ddecabe36d62d71e38733820bd808ba03',
    'm128_v0': '409f609c672d16b368ea97001daa91b7e8c94012',
}
WAIT_TIMEOUT_SECONDS = 1800
POLL_INTERVAL_SECONDS = 10
STABLE_IDLE_SECONDS = 15
SSH_PORTS = {'7.248.102.53': '2222'}


def ssh_prefix(host, tty_disable=True):
    cmd = ['ssh']
    if tty_disable:
        cmd.append('-T')
    cmd += ['-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in SSH_PORTS:
        cmd += ['-p', SSH_PORTS[host]]
    cmd.append('root@' + host)
    return cmd


def ssh_json(host, source, timeout=30):
    p = subprocess.run(
        ssh_prefix(host, tty_disable=True) + ['python3 -B -'],
        input=source, capture_output=True, text=True, timeout=timeout,
    )
    assert p.returncode == 0, f'ssh {host} failed: {(p.stderr or "")[-700:]}'
    return json.loads(p.stdout)


def poll_all_128p():
    p = subprocess.run(['timeout', '45', '/home/hzy/check-npu-status.sh'],
                       capture_output=True, text=True, timeout=50)
    assert p.returncode in (0, 1, 3), f'check-npu-status.sh failed rc={p.returncode}'
    snap = json.loads(p.stdout)
    assert snap['summary']['devices'] == 128
    idle_hosts = set(snap.get('idle_whole_hosts', []))
    pod_idle = {
        pod: {'idle': info['idle'], 'total': info['hosts'] * 8, 'idle_hosts': len(info['idle_hosts'])}
        for pod, info in snap.get('pod_summary', {}).items()
    }
    return snap, idle_hosts, pod_idle


def hosts_have_starting_jobs(hosts):
    cmd = "ps -eo comm=,args= | grep -E '^python[0-9.]*[[:space:]]' | grep -E 'torch\\.distributed\\.run|test_mega_moe\\.py|batch_launch\\.py|worker\\.py|vllm\\.entrypoints|mindie_llm' | grep -v grep | head -n 1"
    for h in hosts:
        p = subprocess.run(ssh_prefix(h, tty_disable=False) + [cmd], capture_output=True, text=True, timeout=12)
        if p.returncode == 0 and (p.stdout or '').strip():
            return True
    return False


def pick_64p_placement(prepared_groups, idle_hosts):
    if 'C32-57-58-59-60' in prepared_groups and 'C32-61-62-63-64' in prepared_groups:
        c64 = prepared_groups['C32-57-58-59-60'] + prepared_groups['C32-61-62-63-64']
        if set(c64) <= idle_hosts:
            return ['C32-57-58-59-60', 'C32-61-62-63-64'], c64
    if 'A32' in prepared_groups and 'B32' in prepared_groups:
        ab = list(prepared_groups['A32']) + list(prepared_groups['B32'])
        if set(ab) <= idle_hosts:
            return ['A32', 'B32'], ab
    if 'B32' in prepared_groups and set(prepared_groups['B32']) <= idle_hosts:
        for name, chosts in prepared_groups.items():
            if name.startswith('C32-') and set(chosts) <= idle_hosts:
                return ['B32', name], list(prepared_groups['B32']) + list(chosts)
    if 'A32' in prepared_groups and set(prepared_groups['A32']) <= idle_hosts:
        for name, chosts in prepared_groups.items():
            if name.startswith('C32-') and set(chosts) <= idle_hosts:
                return ['A32', name], list(prepared_groups['A32']) + list(chosts)
    return None, None


def pick_free_port(master_host):
    code = (
        'import json, socket\n'
        'for port in range(36840, 36920):\n'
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


def acquire_64p_stable(branch, mode, prepared_groups, containers, pod_kind, run_id, state, save):
    started = time.monotonic()
    while True:
        snap, idle_hosts, pod_idle = poll_all_128p()
        groups, hosts = pick_64p_placement(prepared_groups, idle_hosts)
        if groups is not None and not hosts_have_starting_jobs(hosts):
            time.sleep(STABLE_IDLE_SECONDS)
            snap2, idle_hosts2, pod_idle2 = poll_all_128p()
            if set(hosts) <= idle_hosts2 and not hosts_have_starting_jobs(hosts):
                master_addr = hosts[0]
                port = str(pick_free_port(master_addr))
                clients = []
                for node, host in enumerate(hosts):
                    remote = shlex.join([
                        'python3', '-B', str(RUNTIME / 'lease.py'),
                        branch, '256', mode, run_id, str(node),
                        master_addr, port, containers[host], pod_kind[host],
                    ])
                    clients.append(subprocess.Popen(
                        ssh_prefix(host, tty_disable=True) + [remote],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    ))

                def read_marker(proc):
                    return proc.stdout.readline().strip() if select.select([proc.stdout], [], [], 35)[0] else 'LEASE_TIMEOUT'

                with ThreadPoolExecutor(max_workers=8) as pool:
                    markers = list(pool.map(read_marker, clients))
                if markers == ['LEASE_READY'] * 8:
                    for proc in clients:
                        proc.stdin.write('RUN\n')
                        proc.stdin.flush()
                    return groups, hosts, int(port), clients, round(time.monotonic() - started, 1)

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
            pod_idle = pod_idle2

        elapsed = time.monotonic() - started
        state['active_wait_used_seconds'] = round(elapsed, 1)
        state['last_pod_idle'] = pod_idle
        save()
        if elapsed >= WAIT_TIMEOUT_SECONDS:
            raise RuntimeError(f'No stably-idle 64P within {WAIT_TIMEOUT_SECONDS}s for {branch}/{mode}; last_pod_idle={pod_idle}')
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


def summarize(branch, mode, rows, hosts):
    expected_commit = COMMITS[branch]
    assert len(rows) == 64 and {r['rank'] for r in rows} == set(range(64)), f'Incomplete ranks: {len(rows)}'
    assert all(
        r.get('pass_') and r.get('world') == 64 and r.get('commit') == expected_commit
        and r.get('output_verified_after_measurement') for r in rows
    ), 'Not all 64 ranks passed'
    assert all(bool(r.get('timer')) == (mode == 'profile' and r['rank'] == 0) for r in rows), 'Rank0-only timer rule violated'
    rows = sorted(rows, key=lambda r: r['rank'])
    refs = [s['reference_cycle'] for s in rows[0]['clock_samples']]
    assert len(refs) == 50 and all([s['reference_cycle'] for s in r['clock_samples']] == refs for r in rows)
    assert all(len(r['durations_us']) == 50 and r['verified_aligned_launches'] == 106 for r in rows)
    rounds = [max(r['durations_us'][i] for r in rows) for i in range(50)]
    out = dict(
        branch=branch,
        commit=expected_commit,
        world=64,
        bs=256,
        mode=mode,
        union_sync='v5' if branch == 'dual_v5' else None,
        dispatch_urma=False,
        combine_urma=True,
        profiling_scope='rank0-only' if mode == 'profile' else 'disabled',
        validated_rank_count=64,
        correctness=dict(rounds=3, finite_output='PASS', repeated_output='PASS', mte_reference='PASS', expert_counts='PASS'),
        metrics=stats(rounds),
        aggregate_tokens_per_second=round(64 * 256 / (statistics.mean(rounds) / 1e6), 2),
        clock_alignment=dict(
            status='PASS',
            measured_rounds=50,
            aligned_launches_per_rank=106,
            max_release_skew_us=round(max(r['max_measured_release_skew_us'] for r in rows), 3),
            max_calibration_error_bound_us=round(max(r['max_calibration_error_bound_us'] for r in rows), 3),
        ),
    )
    if mode == 'profile':
        r0 = rows[0]
        assert all('trace_zip' not in r for r in rows[1:]), 'Non-rank0 trace_zip forbidden'
        prof = r0['profile']
        fixed_50 = {}
        for fam in ['KERNEL_TIMING', 'AIV_METADATA', 'AIC_METADATA_WAIT', 'AIC_END_SYNC',
                    'AIV_FINAL_CROSS_RANK_WAIT', 'AIV_OUTPUT_SYNC', 'AIV_FINAL_REDUCE_POLL']:
            vals_max = [rnd[fam]['max_lane_us'] for rnd in r0['fixed_timer_rounds'] if fam in rnd]
            vals_env = [rnd[fam]['envelope_us'] for rnd in r0['fixed_timer_rounds'] if fam in rnd]
            if vals_max:
                fixed_50[fam] = dict(
                    mean_max_lane_us=round(statistics.mean(vals_max), 3),
                    mean_envelope_us=round(statistics.mean(vals_env), 3),
                    rounds=len(vals_max),
                )
        compact_fams = [
            dict(
                family=f['family'],
                events=f['events'],
                first_us=round(f['first_us'], 2),
                last_us=round(f['last_us'], 2),
                envelope_us=round(f['envelope_us'], 2),
                rank_union_us=round(f['rank_union_us'], 2),
                max_lane_union_us=round(f['max_lane_union_us'], 2),
            )
            for f in prof['families']
        ]
        out['rank0_profile'] = dict(
            rank=0,
            host=hosts[0],
            timer_protocol=prof['timer_protocol'],
            trace_iteration=prof['trace_iteration'],
            event_duration_us=prof['event_duration_us'],
            kernel_span_us=round(prof['kernel_span_us'], 3),
            event_outside_native_timer_us=prof['event_outside_native_timer_us'],
            aic_lane_duration_us=round(prof['aic_lane_duration_us'], 3),
            aic_partition_us={k: round(v, 3) for k, v in prof['aic_partition_us'].items()},
            fixed_timer_50_rounds=fixed_50,
            families=compact_fams,
            trace_events=r0['trace_events'],
            trace_zip=r0['trace_zip'],
            trace_zip_bytes=r0['trace_zip_bytes'],
            trace_zip_sha256=r0['trace_zip_sha256'],
        )
    return out


def main():
    once_tag = sys.argv[1] if len(sys.argv) > 1 else 'r1'
    cases_plan = [
        ('dual_v5', 'profile'),
        ('m128_v0', 'baseline'),
        ('m128_v0', 'profile'),
    ]
    with open('/tmp/bs256-v5-vs-v0-profile64.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        offline = json.loads((ROOT / 'offline-state.json').read_text())
        assert offline['pass_'] and offline['world'] == 64
        for name, digest in offline['runtime_hashes'].items():
            assert hashlib.sha256((RUNTIME / name).read_bytes()).hexdigest() == digest, f'Runtime hash changed: {name}'

        with (ROOT / f'once-compare-{once_tag}.json').open('x') as f:
            json.dump(dict(started_at_utc=datetime.now(timezone.utc).isoformat(), plan=cases_plan, tag=once_tag), f)

        state = dict(
            stage='starting',
            pass_=False,
            commits=COMMITS,
            world=64,
            bs=256,
            profiling_scope='rank0-only',
            runtime_jit_compilation=False,
            source_modified=False,
            cases=[],
        )

        def save():
            state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
            tmp = ROOT / 'benchmark-state.tmp'
            tmp.write_text(json.dumps(state, indent=2))
            tmp.replace(ROOT / 'benchmark-state.json')

        save()
        try:
            for idx, (branch, mode) in enumerate(cases_plan):
                run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + f'-{branch}-{mode}-{once_tag}'
                state.update(stage=f'waiting_{branch}_{mode}', active_case=f'{branch}/{mode}', active_run_id=run_id)
                save()
                groups, hosts, port, clients, wait_sec = acquire_64p_stable(
                    branch, mode, offline['prepared_groups'], offline['containers'], offline['pod_kind'], run_id, state, save
                )
                state.update(stage=f'running_{branch}_{mode}', selected_groups=groups, selected_hosts=hosts, master_port=port)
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
                node_errors = [n['errors'] for n in nodes if n['errors']]
                rows = [row for node in nodes for row in node['rows']]
                assert all(e['exit_code'] == 0 for e in exits), f'{branch}/{mode} worker failure: exits={exits}, errors={node_errors}'
                res = summarize(branch, mode, rows, hosts)
                res.update(run_id=run_id, selected_groups=groups, selected_hosts=hosts, wait_seconds=wait_sec)
                state['cases'].append(res)
                save()

            state.update(stage='benchmark_complete', pass_=True)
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
