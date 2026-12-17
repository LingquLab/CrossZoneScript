"""30-min idle wait & 64P BS256 dual-group-m128-v5 (4294409) benchmark + fast/P50/slowest 3-trace profiling (r2)."""
import json
import sys

import common

RUN_64P_R2_JUMP = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import shlex
import statistics
import subprocess
import time

ROOT = Path('/dev/shm/dual-v5-4294409-64p-bs256-20261217')
RUNTIME = ROOT / 'runtime'
CTR_NAME = 'megamoe_hzy_p257'
COMMIT = '4294409edd07e03c9202560340fc49c5b26fb7b4'
WAIT_TIMEOUT_SECONDS = 1800
POLL_INTERVAL_SECONDS = 3
STABLE_RECHECK_SECONDS = 5
MAX_ATTEMPTS_PER_MODE = 3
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


def scp_from(host, src, dst):
    cmd = ['scp', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in SSH_PORTS:
        cmd += ['-P', SSH_PORTS[host]]
    cmd += [f'root@{host}:{src}', str(dst)]
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)


def ssh_json(host, source, timeout=30):
    p = subprocess.run(
        ssh_prefix(host, tty_disable=True) + ['python3 -B -'],
        input=source, capture_output=True, text=True, timeout=timeout,
    )
    assert p.returncode == 0, f'ssh {host} failed: {(p.stderr or "")[-700:]}'
    return json.loads(p.stdout)


def podc_claimed():
    p = subprocess.run(
        ssh_prefix('7.248.102.57', tty_disable=False) + ['test -f /tmp/CLAIM_00870334'],
        capture_output=True, text=True, timeout=10,
    )
    return p.returncode == 0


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


def pick_64p_placement(prepared_groups, idle_hosts, allow_podc):
    if allow_podc and 'C32-57-58-59-60' in prepared_groups and 'C32-61-62-63-64' in prepared_groups:
        c64 = prepared_groups['C32-57-58-59-60'] + prepared_groups['C32-61-62-63-64']
        if set(c64) <= idle_hosts:
            return ['C32-57-58-59-60', 'C32-61-62-63-64'], c64
    if 'A32' in prepared_groups and 'B32' in prepared_groups:
        ab = list(prepared_groups['A32']) + list(prepared_groups['B32'])
        if set(ab) <= idle_hosts:
            return ['A32', 'B32'], ab
    if allow_podc:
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
        'for port in range(37800, 37950):\n'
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


def wait_and_launch(mode, prepared_groups, run_id, deadline, state, save):
    started = time.monotonic()
    last_claim_check = 0.0
    allow_podc = True
    while True:
        now = time.monotonic()
        if now - last_claim_check >= 15.0:
            allow_podc = not podc_claimed()
            last_claim_check = now
        _, idle_hosts, pod_idle = poll_all_128p()
        groups, hosts = pick_64p_placement(prepared_groups, idle_hosts, allow_podc)
        if groups is not None:
            time.sleep(STABLE_RECHECK_SECONDS)
            _, idle_hosts2, pod_idle2 = poll_all_128p()
            if set(hosts) <= idle_hosts2:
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
                return groups, hosts, int(port), clients, round(time.monotonic() - started, 1)
            pod_idle = pod_idle2

        rem = deadline - time.monotonic()
        state['active_wait_used_seconds'] = round(WAIT_TIMEOUT_SECONDS - max(0.0, rem), 1)
        state['podc_claimed'] = (not allow_podc)
        state['last_pod_idle'] = pod_idle
        save()
        if rem <= 0:
            raise RuntimeError(
                f'No idle 64P within {WAIT_TIMEOUT_SECONDS}s for {mode}; '
                f'podc_claimed={not allow_podc}, last_pod_idle={pod_idle}'
            )
        time.sleep(min(POLL_INTERVAL_SECONDS, max(0.0, rem)))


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


def compact_rank_profile(label, r, hosts, selected_dir):
    host = hosts[r['rank'] // 8]
    prof = r['profile']
    dst_name = f"{label}_rank{r['rank']:04d}_profile.zip"
    dst_path = selected_dir / dst_name
    scp_from(host, r['trace_zip'], dst_path)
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
    return dict(
        label=label,
        rank=r['rank'],
        host=host,
        rank_mean_event_us=r['mean_duration_us'],
        trace_iteration=prof['trace_iteration'],
        event_duration_us=prof['event_duration_us'],
        kernel_span_us=round(prof['kernel_span_us'], 3),
        event_outside_native_timer_us=prof['event_outside_native_timer_us'],
        aic_lane_duration_us=round(prof['aic_lane_duration_us'], 3),
        aic_partition_us={k: round(v, 3) for k, v in prof['aic_partition_us'].items()},
        fixed_timer_50_rounds=r['fixed_timer_50_rounds'],
        families=compact_fams,
        source_trace_zip=r['trace_zip'],
        retained_jump_zip=str(dst_path),
        trace_zip_bytes=r['trace_zip_bytes'],
        trace_zip_sha256=r['trace_zip_sha256'],
    )


def summarize(mode, rows, hosts, run_id):
    assert len(rows) == 64 and {r['rank'] for r in rows} == set(range(64)), f'Incomplete ranks: {len(rows)}'
    assert all(
        r.get('pass_') and r.get('world') == 64 and r.get('commit') == COMMIT
        and r.get('output_verified_after_measurement') for r in rows
    ), 'Not all 64 ranks passed'
    rows = sorted(rows, key=lambda r: r['rank'])
    refs = [s['reference_cycle'] for s in rows[0]['clock_samples']]
    assert len(refs) == 50 and all([s['reference_cycle'] for s in r['clock_samples']] == refs for r in rows)
    assert all(len(r['durations_us']) == 50 and r['verified_aligned_launches'] == 106 for r in rows)
    rounds = [max(r['durations_us'][i] for r in rows) for i in range(50)]
    out = dict(
        branch='dual_v5',
        commit=COMMIT,
        world=64,
        num_experts=384,
        bs=256,
        topk=6,
        mode=mode,
        union_sync='v5',
        combine_urma=True,
        dispatch_urma=False,
        profiling_retention='fast_p50_slowest_only' if mode == 'profile' else 'disabled',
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
        ordered = sorted(rows, key=lambda r: (r['mean_duration_us'], r['rank']))
        picks = [
            ('fast', ordered[0]),
            ('p50', ordered[len(ordered) // 2]),
            ('slowest', ordered[-1]),
        ]
        selected_dir = ROOT / 'selected-traces' / run_id
        selected_dir.mkdir(parents=True, exist_ok=True)
        out['selected_traces'] = [compact_rank_profile(lbl, r, hosts, selected_dir) for lbl, r in picks]
        out['rank_latency_spread_us'] = dict(
            fast_rank=ordered[0]['rank'], fast_mean_us=ordered[0]['mean_duration_us'],
            p50_rank=ordered[len(ordered) // 2]['rank'], p50_mean_us=ordered[len(ordered) // 2]['mean_duration_us'],
            slowest_rank=ordered[-1]['rank'], slowest_mean_us=ordered[-1]['mean_duration_us'],
        )
    return out


once_tag = 'r2'
modes_plan = ['baseline', 'profile']
with open('/tmp/dual-v5-4294409-64p-bs256-r2.lock', 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    offline = json.loads((ROOT / 'offline-state.json').read_text())
    assert offline['pass_'] and offline['world'] == 64

    with (ROOT / f'once-64p-{once_tag}.json').open('x') as f:
        json.dump(dict(started_at_utc=datetime.now(timezone.utc).isoformat(), plan=modes_plan, tag=once_tag, commit=COMMIT), f)

    state = dict(
        stage='starting',
        pass_=False,
        commit=COMMIT,
        world=64,
        bs=256,
        union_sync='v5',
        combine_urma=True,
        dispatch_urma=False,
        profiling_retention='fast_p50_slowest_only',
        runtime_jit_compilation=False,
        cases=[],
        attempts=[],
    )

    def save():
        state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
        tmp = ROOT / 'benchmark-state.tmp'
        tmp.write_text(json.dumps(state, indent=2))
        tmp.replace(ROOT / 'benchmark-state.json')

    save()
    try:
        global_deadline = time.monotonic() + WAIT_TIMEOUT_SECONDS
        for mode in modes_plan:
            mode_done = False
            last_err = None
            deadline = max(global_deadline, time.monotonic() + 300) if state['cases'] else global_deadline
            for attempt in range(1, MAX_ATTEMPTS_PER_MODE + 1):
                run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + f'-dual_v5-4294409-64p-{mode}-{once_tag}-a{attempt}'
                state.update(stage=f'waiting_{mode}_a{attempt}', active_mode=mode, active_run_id=run_id)
                save()
                groups, hosts, port, clients, wait_sec = wait_and_launch(
                    mode, offline['prepared_groups'], run_id, deadline, state, save
                )
                state.update(stage=f'running_{mode}_a{attempt}', selected_groups=groups, selected_hosts=hosts, master_port=port)
                save()

                def wait_client(proc):
                    out, err = proc.communicate(timeout=660)
                    return dict(exit_code=proc.returncode, stdout_tail=out.splitlines()[-2:], stderr_tail=err.splitlines()[-2:])

                with ThreadPoolExecutor(max_workers=8) as pool:
                    exits = list(pool.map(wait_client, clients))
                with ThreadPoolExecutor(max_workers=8) as pool:
                    nodes = list(pool.map(lambda item: collect_node(item[1], item[0], run_id), enumerate(hosts)))
                node_errors = [n['errors'] for n in nodes if n['errors']]
                rows = [row for node in nodes for row in node['rows']]
                if all(e['exit_code'] == 0 for e in exits):
                    try:
                        res = summarize(mode, rows, hosts, run_id)
                        res.update(run_id=run_id, attempt=attempt, selected_groups=groups, selected_hosts=hosts, wait_seconds=wait_sec)
                        state['cases'].append(res)
                        save()
                        mode_done = True
                        break
                    except Exception as exc:
                        last_err = f'summarize failed: {type(exc).__name__}: {str(exc)[:400]}'
                else:
                    last_err = f'exits={[e["exit_code"] for e in exits]} errors={str(node_errors)[:500]}'
                state['attempts'].append(dict(mode=mode, attempt=attempt, run_id=run_id, groups=groups, error=last_err))
                save()
                if attempt < MAX_ATTEMPTS_PER_MODE and time.monotonic() < deadline - 15:
                    time.sleep(15)
                else:
                    break
            if not mode_done:
                raise RuntimeError(f'{mode} failed after attempts: {last_err}')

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
    result = common.jump(RUN_64P_R2_JUMP, 3460)
    print(json.dumps(result))
    return 0 if result.get('pass_') else 1


if __name__ == '__main__':
    raise SystemExit(main())
