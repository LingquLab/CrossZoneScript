"""Run 16P M128 (409f609) BS32 E96 topk6 V0 (combine_urma=True, dispatch_urma=False) Rank0 profiling + baseline on Pod-B/A."""
import json
import sys

import common

RUN_16P_JUMP = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import shlex
import statistics
import subprocess
import time

ROOT = Path('/dev/shm/m128-409f609-16p-bs32-e96-v0-20261216')
RUNTIME = ROOT / 'runtime'
CTR_NAME = 'megamoe_hzy_p257'
COMMIT = '409f609c672d16b368ea97001daa91b7e8c94012'
WAIT_TIMEOUT_SECONDS = 600
POLL_INTERVAL_SECONDS = 3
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


def pick_16p_pair(offline, idle_hosts):
    b_idle = [h for h in offline['valid_b'] if h in idle_hosts]
    if len(b_idle) >= 2:
        return 'Pod-B', b_idle[:2]
    a_idle = [h for h in offline['valid_a'] if h in idle_hosts]
    if len(a_idle) >= 2:
        return 'Pod-A', a_idle[:2]
    return None, None


def pick_free_port(master_host):
    code = (
        'import json, socket\n'
        'for port in range(37400, 37550):\n'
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


def wait_and_launch(mode, offline, run_id, state, save):
    started = time.monotonic()
    while True:
        _, idle_hosts, pod_idle = poll_all_128p()
        pod_name, hosts = pick_16p_pair(offline, idle_hosts)
        if hosts is not None:
            master_addr = hosts[0]
            port = str(pick_free_port(master_addr))
            clients = []
            for node, host in enumerate(hosts):
                inner_cmd = (
                    '. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && '
                    'exec python3 -B ' + shlex.join([
                        str(RUNTIME / 'launch.py'), mode, run_id, str(node), master_addr, port,
                    ])
                )
                remote = shlex.join(['docker', 'exec', CTR_NAME, 'bash', '-c', inner_cmd])
                clients.append(subprocess.Popen(
                    ssh_prefix(host, tty_disable=True) + [remote],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                ))
            return pod_name, hosts, int(port), clients, round(time.monotonic() - started, 1)

        elapsed = time.monotonic() - started
        state['active_wait_used_seconds'] = round(elapsed, 1)
        state['last_pod_idle'] = pod_idle
        save()
        if elapsed >= WAIT_TIMEOUT_SECONDS:
            raise RuntimeError(f'No idle 16P pair in Pod-B/A within {WAIT_TIMEOUT_SECONDS}s; last_pod_idle={pod_idle}')
        time.sleep(min(POLL_INTERVAL_SECONDS, max(0.0, WAIT_TIMEOUT_SECONDS - elapsed)))


def collect_node(host, node, run_id):
    probe = (
        "import json, pathlib\n"
        f"root = pathlib.Path({str(ROOT)!r})\n"
        f"folder = root / 'results' / {run_id!r}\n"
        "rows = []\n"
        f"for rank in range({node * 8}, {(node + 1) * 8}):\n"
        "    p = folder / f'rank{rank:04d}.json'\n"
        "    if p.is_file():\n"
        "        rows.append(json.loads(p.read_text()))\n"
        f"p = folder / 'node{node}-worker.log'\n"
        "errors = []\n"
        "if p.is_file():\n"
        "    for line in p.read_text(errors='replace').splitlines():\n"
        "        if any(k in line for k in ['Error:', 'error:', 'AssertionError', 'compilation disabled', 'Exception']):\n"
        "            errors.append(line[-400:])\n"
        "            if len(errors) >= 6:\n"
        "                break\n"
        "print(json.dumps(dict(rows=rows, errors=errors, log=str(p))))\n"
    )
    wrapper = (
        'import subprocess, sys\n'
        'p = subprocess.run(["docker", "exec", "-i", ' + repr(CTR_NAME) + ', "python3", "-B", "-"], '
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


def summarize(mode, rows, hosts):
    assert len(rows) == 16 and {r['rank'] for r in rows} == set(range(16)), f'Incomplete ranks: {len(rows)}'
    assert all(
        r.get('pass_') and r.get('world') == 16 and r.get('commit') == COMMIT
        and r.get('output_verified_after_measurement') for r in rows
    ), 'Not all 16 ranks passed'
    assert all(bool(r.get('timer')) == (mode == 'profile' and r['rank'] == 0) for r in rows), 'Rank0-only timer rule violated'
    rows = sorted(rows, key=lambda r: r['rank'])
    refs = [s['reference_cycle'] for s in rows[0]['clock_samples']]
    assert len(refs) == 50 and all([s['reference_cycle'] for s in r['clock_samples']] == refs for r in rows)
    assert all(len(r['durations_us']) == 50 and r['verified_aligned_launches'] == 106 for r in rows)
    rounds = [max(r['durations_us'][i] for r in rows) for i in range(50)]
    out = dict(
        branch='m128_v0',
        commit=COMMIT,
        world=16,
        num_experts=96,
        bs=32,
        topk=6,
        interleave_nz=True,
        mode=mode,
        union_sync=None,
        combine_urma=True,
        dispatch_urma=False,
        profiling_scope='rank0-only' if mode == 'profile' else 'disabled',
        validated_rank_count=16,
        correctness=dict(rounds=3, finite_output='PASS', repeated_output='PASS', mte_reference='PASS', expert_counts='PASS'),
        metrics=stats(rounds),
        aggregate_tokens_per_second=round(16 * 32 / (statistics.mean(rounds) / 1e6), 2),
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


once_tag = 'r1'
modes_plan = ['profile', 'baseline']
with open('/tmp/m128-16p-bs32-e96-v0.lock', 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    offline = json.loads((ROOT / 'offline-state.json').read_text())
    assert offline['pass_'] and offline['world'] == 16

    with (ROOT / f'once-16p-{once_tag}.json').open('x') as f:
        json.dump(dict(started_at_utc=datetime.now(timezone.utc).isoformat(), plan=modes_plan, tag=once_tag), f)

    state = dict(
        stage='starting',
        pass_=False,
        commit=COMMIT,
        world=16,
        num_experts=96,
        bs=32,
        topk=6,
        combine_urma=True,
        dispatch_urma=False,
        union_sync=None,
        profiling_scope='rank0-only',
        runtime_jit_compilation=False,
        cases=[],
    )

    def save():
        state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
        tmp = ROOT / 'benchmark-state.tmp'
        tmp.write_text(json.dumps(state, indent=2))
        tmp.replace(ROOT / 'benchmark-state.json')

    save()
    try:
        for mode in modes_plan:
            run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + f'-m128-16p-bs32-{mode}-{once_tag}'
            state.update(stage=f'waiting_{mode}', active_mode=mode, active_run_id=run_id)
            save()
            pod_name, hosts, port, clients, wait_sec = wait_and_launch(mode, offline, run_id, state, save)
            state.update(stage=f'running_{mode}', selected_pod=pod_name, selected_hosts=hosts, master_port=port)
            save()

            def wait_client(proc):
                out, err = proc.communicate(timeout=510)
                return dict(exit_code=proc.returncode, stdout_tail=out.splitlines()[-2:], stderr_tail=err.splitlines()[-2:])

            with ThreadPoolExecutor(max_workers=2) as pool:
                exits = list(pool.map(wait_client, clients))
            with ThreadPoolExecutor(max_workers=2) as pool:
                nodes = list(pool.map(lambda item: collect_node(item[1], item[0], run_id), enumerate(hosts)))
            (ROOT / f'{run_id}-records.json').write_text(json.dumps(nodes))
            node_errors = [n['errors'] for n in nodes if n['errors']]
            rows = [row for node in nodes for row in node['rows']]
            assert all(e['exit_code'] == 0 for e in exits), f'{mode} failure: exits={exits}, errors={node_errors}'
            res = summarize(mode, rows, hosts)
            res.update(run_id=run_id, selected_pod=pod_name, selected_hosts=hosts, wait_seconds=wait_sec)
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
    raise SystemExit(0 if state['pass_'] else 1)
'''


def main():
    result = common.jump(RUN_16P_JUMP, 1500)
    print(json.dumps(result))
    return 0 if result.get('pass_') else 1


if __name__ == '__main__':
    raise SystemExit(main())
