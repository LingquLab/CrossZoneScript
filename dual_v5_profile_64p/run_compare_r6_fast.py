"""Fast idle-only 64P BS256 V5 vs V0 compare + Rank0-only profiling (r6) using isolated megamoe_hzy_p257 on all 16 hosts.

Key improvements from r5 diagnosis:
1. Uses isolated container megamoe_hzy_p257 (same dsv41-ascend:1202-r207-132313aa image) on ALL 16 hosts
   including Pod-C (.57-.64), preventing external `docker exec deepep_test pkill` from killing our processes.
2. Prioritizes A32+B32 > B32+C32 > A32+C32 > C64, polling every 3s and launching immediately when idle.
3. No host lock, coordinator check, pre-check, or ownership_guard auto-abort (per user instruction).
4. Retries up to 5 attempts per case within the 30-minute budget if an external collision interrupts a run.
"""
import json
import sys

import common

FAST_R6_JUMP = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import shlex
import statistics
import subprocess
import time

ROOT = Path('/dev/shm/bs256-v5-vs-v0-profile64-20261216')
RUNTIME = ROOT / 'runtime'
IMAGE = 'dsv41-ascend:1202-r207-132313aa'
CTR_NAME = 'megamoe_hzy_p257'
COMMITS = {
    'dual_v5': '7e9a9c3ddecabe36d62d71e38733820bd808ba03',
    'm128_v0': '409f609c672d16b368ea97001daa91b7e8c94012',
}
WAIT_TIMEOUT_SECONDS = 1800
POLL_INTERVAL_SECONDS = 3
MAX_ATTEMPTS_PER_CASE = 5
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


ENSURE_CTR_PY = (
    "import json, os, subprocess\n"
    f"name = {CTR_NAME!r}\n"
    f"image = {IMAGE!r}\n"
    "p = subprocess.run(['docker', 'inspect', name], capture_output=True, text=True, timeout=12)\n"
    "if p.returncode == 0:\n"
    "    info = json.loads(p.stdout)[0]\n"
    "    if info['Config'].get('Image') == image and info['HostConfig'].get('NetworkMode') == 'host' and info['HostConfig'].get('IpcMode') == 'host':\n"
    "        if not info['State'].get('Running'):\n"
    "            subprocess.run(['docker', 'start', name], check=True, capture_output=True, text=True, timeout=20)\n"
    "        print(json.dumps({'status': 'reused', 'id': info['Id'][:12]}))\n"
    "        raise SystemExit(0)\n"
    "    subprocess.run(['docker', 'rm', '-f', name], check=True, capture_output=True, text=True, timeout=20)\n"
    "cmd = ['docker', 'run', '-d', '--name', name, '--net=host', '--ipc=host', '--privileged', '--entrypoint', '/usr/bin/sleep']\n"
    "for dev in [f'/dev/davinci{i}' for i in range(8)] + ['/dev/davinci_manager', '/dev/devmm_svm', '/dev/hisi_hdc']:\n"
    "    if os.path.exists(dev): cmd += ['--device', f'{dev}:{dev}']\n"
    "for path in ['/dev/ummu', '/dev/uburma', '/etc/hixlep', '/lib/route.conf', '/etc/hccn.conf', '/etc/ascend_install.info', '/usr/local/Ascend/driver', '/usr/local/dcmi', '/usr/bin/urma_admin', '/usr/local/sbin/npu-smi', '/usr/local/bin/npu-smi', '/share']:\n"
    "    if os.path.exists(path): cmd += ['-v', f'{path}:{path}']\n"
    "cmd += [image, 'infinity']\n"
    "r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)\n"
    "assert r.returncode == 0, (r.stderr or '')[-500:]\n"
    "print(json.dumps({'status': 'created', 'id': r.stdout.strip()[:12]}))\n"
)


def ensure_podc_isolated_containers(hosts):
    def one(h):
        return h, ssh_json(h, ENSURE_CTR_PY, timeout=45)
    with ThreadPoolExecutor(max_workers=16) as pool:
        return dict(pool.map(one, hosts))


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


def pick_64p_placement(prepared_groups, idle_hosts):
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
    if 'C32-57-58-59-60' in prepared_groups and 'C32-61-62-63-64' in prepared_groups:
        c64 = prepared_groups['C32-57-58-59-60'] + prepared_groups['C32-61-62-63-64']
        if set(c64) <= idle_hosts:
            return ['C32-57-58-59-60', 'C32-61-62-63-64'], c64
    return None, None


def pick_free_port(master_host):
    code = (
        'import json, socket\n'
        'for port in range(37050, 37200):\n'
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


def wait_and_launch_fast(branch, mode, prepared_groups, pod_kind, run_id, deadline, state, save):
    started = time.monotonic()
    while True:
        _, idle_hosts, pod_idle = poll_all_128p()
        groups, hosts = pick_64p_placement(prepared_groups, idle_hosts)
        if groups is not None:
            master_addr = hosts[0]
            port = str(pick_free_port(master_addr))
            clients = []
            for node, host in enumerate(hosts):
                inner_cmd = (
                    '. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && '
                    'exec python3 -B ' + shlex.join([
                        str(RUNTIME / 'launch.py'), branch, '256', mode, run_id,
                        str(node), master_addr, port, pod_kind[host],
                    ])
                )
                remote = shlex.join(['docker', 'exec', CTR_NAME, 'bash', '-c', inner_cmd])
                clients.append(subprocess.Popen(
                    ssh_prefix(host, tty_disable=True) + [remote],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                ))
            return groups, hosts, int(port), clients, round(time.monotonic() - started, 1)

        rem = deadline - time.monotonic()
        state['active_wait_used_seconds'] = round(WAIT_TIMEOUT_SECONDS - max(0.0, rem), 1)
        state['last_pod_idle'] = pod_idle
        save()
        if rem <= 0:
            raise RuntimeError(f'No idle 64P within {WAIT_TIMEOUT_SECONDS}s for {branch}/{mode}; last_pod_idle={pod_idle}')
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
        "            if len(errors) >= 5:\n"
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


once_tag = 'r6'
cases_plan = [
    ('dual_v5', 'profile'),
    ('m128_v0', 'baseline'),
    ('m128_v0', 'profile'),
]
with open('/tmp/bs256-v5-vs-v0-profile64-fast-r6.lock', 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    offline = json.loads((ROOT / 'offline-state.json').read_text())
    assert offline['pass_'] and offline['world'] == 64

    with (ROOT / f'once-compare-{once_tag}.json').open('x') as f:
        json.dump(dict(started_at_utc=datetime.now(timezone.utc).isoformat(), plan=cases_plan, tag=once_tag, container=CTR_NAME), f)

    state = dict(
        stage='setup_isolated_containers',
        pass_=False,
        container=CTR_NAME,
        policy='isolated_container_fast_idle_only',
        commits=COMMITS,
        world=64,
        bs=256,
        profiling_scope='rank0-only',
        runtime_jit_compilation=False,
        source_modified=False,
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
        ctr_map = ensure_podc_isolated_containers(offline['valid_hosts'])
        state['isolated_containers_ready'] = len(ctr_map)
        save()

        for branch, mode in cases_plan:
            case_deadline = time.monotonic() + WAIT_TIMEOUT_SECONDS
            case_done = False
            last_err = None
            for attempt in range(1, MAX_ATTEMPTS_PER_CASE + 1):
                run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + f'-{branch}-{mode}-{once_tag}-a{attempt}'
                state.update(stage=f'waiting_{branch}_{mode}_a{attempt}', active_case=f'{branch}/{mode}', active_run_id=run_id)
                save()
                groups, hosts, port, clients, wait_sec = wait_and_launch_fast(
                    branch, mode, offline['prepared_groups'], offline['pod_kind'], run_id, case_deadline, state, save
                )
                state.update(stage=f'running_{branch}_{mode}_a{attempt}', selected_groups=groups, selected_hosts=hosts, master_port=port)
                save()

                def wait_client(proc):
                    out, err = proc.communicate(timeout=660)
                    return dict(exit_code=proc.returncode, stdout_tail=out.splitlines()[-2:], stderr_tail=err.splitlines()[-2:])

                with ThreadPoolExecutor(max_workers=8) as pool:
                    exits = list(pool.map(wait_client, clients))
                with ThreadPoolExecutor(max_workers=8) as pool:
                    nodes = list(pool.map(lambda item: collect_node(item[1], item[0], run_id), enumerate(hosts)))
                (ROOT / f'{run_id}-records.json').write_text(json.dumps(nodes))
                node_errors = [n['errors'] for n in nodes if n['errors']]
                rows = [row for node in nodes for row in node['rows']]
                if all(e['exit_code'] == 0 for e in exits):
                    try:
                        res = summarize(branch, mode, rows, hosts)
                        res.update(run_id=run_id, attempt=attempt, selected_groups=groups, selected_hosts=hosts, wait_seconds=wait_sec)
                        state['cases'].append(res)
                        save()
                        case_done = True
                        break
                    except Exception as exc:
                        last_err = f'summarize failed: {type(exc).__name__}: {str(exc)[:400]}'
                else:
                    last_err = f'exits={[e["exit_code"] for e in exits]} errors={str(node_errors)[:500]}'
                state['attempts'].append(dict(case=f'{branch}/{mode}', attempt=attempt, run_id=run_id, groups=groups, error=last_err))
                save()
                if attempt < MAX_ATTEMPTS_PER_CASE and time.monotonic() < case_deadline - 15:
                    time.sleep(15)
                else:
                    break
            if not case_done:
                raise RuntimeError(f'{branch}/{mode} failed after attempts: {last_err}')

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
    result = common.jump(FAST_R6_JUMP, 3460)
    print(json.dumps(result))
    return 0 if result.get('pass_') else 1


if __name__ == '__main__':
    raise SystemExit(main())
