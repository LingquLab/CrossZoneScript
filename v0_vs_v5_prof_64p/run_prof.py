"""64P BS256 profiling comparison: M128 V0 (409f609) vs dual-group V5 (4294409).

- Reuses verified offline caches on all 16 hosts (zero rebuild, runtime JIT disabled).
- Enforces clean-latency guard (max_us < 2000 us) to reject external preemption stalls and auto-retry.
- Retains ONLY fast / P50 / slowest (3 individual trace ZIPs per branch, NO multi-rank aggregation)
  and pulls all 6 ZIPs to Green PC with SHA256 verification.
"""
import ast
import base64
import hashlib
import itertools
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = '/dev/shm/bs256-64p-v0-vs-v5-prof-20261217'
CTR_NAME = 'megamoe_hzy_p257'
COMMITS = {
    'm128_v0': '409f609c672d16b368ea97001daa91b7e8c94012',
    'dual_v5': '4294409edd07e03c9202560340fc49c5b26fb7b4',
}
A_HOSTS = ['7.248.102.' + str(n) for n in range(53, 57)]
B_HOSTS = ['7.248.102.' + str(n) for n in range(65, 69)]
C_HOSTS = ['7.248.102.' + str(n) for n in range(57, 65)]
HOSTS = A_HOSTS + B_HOSTS + C_HOSTS
SSH_PORTS = {'7.248.102.53': '2222'}
GROUPS_32P = {
    'A32': list(A_HOSTS),
    'B32': list(B_HOSTS),
    'C32-57-58-59-60': ['7.248.102.57', '7.248.102.58', '7.248.102.59', '7.248.102.60'],
    'C32-61-62-63-64': ['7.248.102.61', '7.248.102.62', '7.248.102.63', '7.248.102.64'],
    **{
        'C32-' + '-'.join(h.rsplit('.', 1)[1] for h in combo): list(combo)
        for combo in itertools.combinations(C_HOSTS, 4)
        if list(combo) not in (
            ['7.248.102.57', '7.248.102.58', '7.248.102.59', '7.248.102.60'],
            ['7.248.102.61', '7.248.102.62', '7.248.102.63', '7.248.102.64'],
        )
    },
}
RUNTIME_FILES = ['profile_analysis.py', 'launch_prof.py', 'worker_prof.py']
LOCAL_TRACE_DIR = Path('D:/7_server_check/crose-zone/bs256-64p-v0-vs-v5-prof-20261217')

JUMP_DRIVER = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import base64
import fcntl
import hashlib
import json
from pathlib import Path
import shlex
import statistics
import subprocess
import time

ROOT = Path(J_ROOT)
RUNTIME = ROOT / 'runtime'
CTR_NAME = J_CTR
COMMITS = J_COMMITS
HOSTS = J_HOSTS
GROUPS = J_GROUPS
SSH_PORTS = J_SSH_PORTS
RFILES = J_RFILES
WAIT_TIMEOUT_SECONDS = 1800
POLL_INTERVAL_SECONDS = 3
STABLE_RECHECK_SECONDS = 5
MAX_ATTEMPTS_PER_BRANCH = 4
CLEAN_MAX_US = 2000.0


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


def deploy_runtime_and_check_hosts():
    host_code = (
        'import base64, hashlib, json, pathlib, subprocess\n'
        f'rdir = pathlib.Path({str(RUNTIME)!r}); rdir.mkdir(parents=True, exist_ok=True)\n'
        f'for name, item in {RFILES!r}.items():\n'
        '    data = base64.b64decode(item["data"])\n'
        '    assert hashlib.sha256(data).hexdigest() == item["sha256"]\n'
        '    (rdir / name).write_bytes(data)\n'
        f'c = subprocess.run(["docker", "inspect", "-f", "{{{{.State.Running}}}}", {CTR_NAME!r}], capture_output=True, text=True, timeout=12)\n'
        'v0 = pathlib.Path("/dev/shm/bs256-v5-vs-v0-profile64-20261216/m128_v0/jit/prepared.json").is_file()\n'
        'v5 = pathlib.Path("/dev/shm/dual-v5-4294409-64p-bs256-20261217/dual_v5/jit/prepared.json").is_file()\n'
        'print(json.dumps({"ok": (c.returncode == 0 and c.stdout.strip() == "true" and v0 and v5), "ctr": c.stdout.strip(), "v0": v0, "v5": v5}))\n'
    )
    def one(h):
        try:
            d = ssh_json(h, host_code, timeout=25)
            return h, d
        except Exception as exc:
            return h, {'ok': False, 'err': str(exc)[:180]}
    with ThreadPoolExecutor(max_workers=16) as pool:
        res = dict(pool.map(one, HOSTS))
    valid = {h for h, d in res.items() if d.get('ok')}
    groups = {name: hs for name, hs in GROUPS.items() if set(hs) <= valid}
    return valid, groups, {h: d for h, d in res.items() if not d.get('ok')}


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
        'for port in range(38000, 38150):\n'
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


def wait_and_launch(branch, prepared_groups, run_id, deadline, state, save):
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
                            str(RUNTIME / 'launch_prof.py'), branch, run_id, str(node), master_addr, port,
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
                f'No idle 64P within {WAIT_TIMEOUT_SECONDS}s for {branch}; '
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
        "            errors.append(line[-300:])\n"
        "            if len(errors) >= 5:\n"
        "                break\n"
        "print(json.dumps(dict(rows=rows, errors=errors)))\n"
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


KEY_FAMS = {
    'KERNEL_TIMING', 'AIV_METADATA', 'AIV_METADATA_ROUTE_SCAN', 'AIV_METADATA_SEND',
    'AIV_METADATA_RECV_PREFIX', 'AIC_METADATA_WAIT', 'AIV_DISPATCH_WAIT', 'AIV_DISPATCH_ISSUE',
    'AIV_DISPATCH_SYNC', 'AIC_GMM1_WAIT', 'AIC_GMM1_ISSUE', 'AIV_SWIGLU_ISSUE',
    'AIC_GMM2_WAIT', 'AIC_GMM2_ISSUE', 'AIV_COMBINE_WAIT', 'AIV_COMBINE_ISSUE',
    'AIV_FINAL_REDUCE_POLL', 'AIV_OUTPUT_SYNC', 'AIC_END_SYNC', 'AIV1_SCHED_POLL',
}


def compact_rank_profile(label, r, hosts, selected_dir):
    host = hosts[r['rank'] // 8]
    prof = r['profile']
    dst_name = f"{label}_rank{r['rank']:04d}_profile.zip"
    dst_path = selected_dir / dst_name
    scp_from(host, r['trace_zip'], dst_path)
    compact_fams = [
        dict(
            family=f['family'],
            first_us=round(f['first_us'], 2),
            last_us=round(f['last_us'], 2),
            envelope_us=round(f['envelope_us'], 2),
            rank_union_us=round(f['rank_union_us'], 2),
            max_lane_union_us=round(f['max_lane_union_us'], 2),
        )
        for f in prof['families'] if f['family'] in KEY_FAMS
    ]
    return dict(
        label=label,
        rank=r['rank'],
        host=host,
        rank_mean_event_us=r['mean_duration_us'],
        event_duration_us=prof['event_duration_us'],
        kernel_span_us=round(prof['kernel_span_us'], 3),
        aic_partition_us={k: round(v, 3) for k, v in prof['aic_partition_us'].items()},
        fixed_timer_50_rounds=r['fixed_timer_50_rounds'],
        families=compact_fams,
        retained_jump_zip=str(dst_path),
        trace_zip_bytes=r['trace_zip_bytes'],
        trace_zip_sha256=r['trace_zip_sha256'],
    )


def summarize(branch, rows, hosts, run_id):
    expected_commit = COMMITS[branch]
    assert len(rows) == 64 and {r['rank'] for r in rows} == set(range(64)), f'Incomplete ranks: {len(rows)}'
    assert all(
        r.get('pass_') and r.get('world') == 64 and r.get('commit') == expected_commit
        and r.get('output_verified_after_measurement') for r in rows
    ), 'Not all 64 ranks passed'
    rows = sorted(rows, key=lambda r: r['rank'])
    refs = [s['reference_cycle'] for s in rows[0]['clock_samples']]
    assert len(refs) == 50 and all([s['reference_cycle'] for s in r['clock_samples']] == refs for r in rows)
    assert all(len(r['durations_us']) == 50 and r['verified_aligned_launches'] == 106 for r in rows)
    rounds = [max(r['durations_us'][i] for r in rows) for i in range(50)]
    st = stats(rounds)
    if st['max_us'] >= CLEAN_MAX_US or st['p95_us'] >= 1000.0:
        raise ValueError(f'contaminated_preemption: max_us={st["max_us"]}, p95_us={st["p95_us"]}, min_us={st["min_us"]}')

    ordered = sorted(rows, key=lambda r: (r['mean_duration_us'], r['rank']))
    picks = [
        ('fast', ordered[0]),
        ('p50', ordered[len(ordered) // 2]),
        ('slowest', ordered[-1]),
    ]
    selected_dir = ROOT / 'selected-traces' / branch
    selected_dir.mkdir(parents=True, exist_ok=True)
    selected_traces = [compact_rank_profile(lbl, r, hosts, selected_dir) for lbl, r in picks]

    return dict(
        branch=branch,
        commit=expected_commit,
        world=64,
        num_experts=384,
        bs=256,
        topk=6,
        mode='profile',
        union_sync='v5' if branch == 'dual_v5' else None,
        combine_urma=True,
        dispatch_urma=False,
        profiling_retention='fast_p50_slowest_only',
        validated_rank_count=64,
        correctness=dict(rounds=3, finite_output='PASS', repeated_output='PASS', mte_reference='PASS', expert_counts='PASS'),
        metrics=st,
        aggregate_tokens_per_second=round(64 * 256 / (statistics.mean(rounds) / 1e6), 2),
        clock_alignment=dict(
            status='PASS',
            measured_rounds=50,
            aligned_launches_per_rank=106,
            max_release_skew_us=round(max(r['max_measured_release_skew_us'] for r in rows), 3),
            max_calibration_error_bound_us=round(max(r['max_calibration_error_bound_us'] for r in rows), 3),
        ),
        rank_latency_spread_us=dict(
            fast_rank=ordered[0]['rank'], fast_mean_us=ordered[0]['mean_duration_us'],
            p50_rank=ordered[len(ordered) // 2]['rank'], p50_mean_us=ordered[len(ordered) // 2]['mean_duration_us'],
            slowest_rank=ordered[-1]['rank'], slowest_mean_us=ordered[-1]['mean_duration_us'],
        ),
        selected_traces=selected_traces,
    )


once_tag = 'r1'
branches_plan = ['m128_v0', 'dual_v5']
ROOT.mkdir(parents=True, exist_ok=True)
with open('/tmp/bs256-64p-v0-vs-v5-prof-20261217.lock', 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    valid_hosts, prepared_groups, bad_hosts = deploy_runtime_and_check_hosts()
    assert len(valid_hosts) >= 8, f'Insufficient ready hosts: {len(valid_hosts)} bad={bad_hosts}'

    with (ROOT / f'once-prof-{once_tag}.json').open('x') as f:
        json.dump(dict(started_at_utc=datetime.now(timezone.utc).isoformat(), plan=branches_plan, commits=COMMITS), f)

    state = dict(
        stage='starting',
        pass_=False,
        commits=COMMITS,
        world=64,
        bs=256,
        profiling_retention='fast_p50_slowest_only',
        runtime_jit_compilation=False,
        valid_host_count=len(valid_hosts),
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
        for branch in branches_plan:
            done = False
            last_err = None
            deadline = max(global_deadline, time.monotonic() + 600) if state['cases'] else global_deadline
            for attempt in range(1, MAX_ATTEMPTS_PER_BRANCH + 1):
                run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + f'-{branch}-64p-prof-{once_tag}-a{attempt}'
                state.update(stage=f'waiting_{branch}_a{attempt}', active_branch=branch, active_run_id=run_id)
                save()
                groups, hosts, port, clients, wait_sec = wait_and_launch(
                    branch, prepared_groups, run_id, deadline, state, save
                )
                state.update(stage=f'running_{branch}_a{attempt}', selected_groups=groups, selected_hosts=hosts, master_port=port)
                save()

                def wait_client(proc):
                    out, err = proc.communicate(timeout=660)
                    return dict(exit_code=proc.returncode)

                with ThreadPoolExecutor(max_workers=8) as pool:
                    exits = list(pool.map(wait_client, clients))
                with ThreadPoolExecutor(max_workers=8) as pool:
                    nodes = list(pool.map(lambda item: collect_node(item[1], item[0], run_id), enumerate(hosts)))
                node_errors = [n['errors'] for n in nodes if n['errors']]
                rows = [row for node in nodes for row in node['rows']]
                if all(e['exit_code'] == 0 for e in exits):
                    try:
                        res = summarize(branch, rows, hosts, run_id)
                        res.update(run_id=run_id, attempt=attempt, selected_groups=groups, selected_hosts=hosts, wait_seconds=wait_sec)
                        state['cases'].append(res)
                        save()
                        done = True
                        break
                    except Exception as exc:
                        last_err = f'{type(exc).__name__}: {str(exc)[:300]}'
                else:
                    last_err = f'exits={[e["exit_code"] for e in exits]} errors={str(node_errors)[:300]}'
                state['attempts'].append(dict(branch=branch, attempt=attempt, run_id=run_id, groups=groups, error=last_err))
                save()
                if attempt < MAX_ATTEMPTS_PER_BRANCH and time.monotonic() < deadline - 15:
                    time.sleep(15)
                else:
                    break
            if not done:
                raise RuntimeError(f'{branch} profiling failed after attempts: {last_err}')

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


def ssh_exe():
    p = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    return str(p) if p.is_file() else (shutil.which('ssh') or 'ssh')


def scp_exe():
    p = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/scp.exe'
    return str(p) if p.is_file() else (shutil.which('scp') or 'scp')


def encoded(names):
    out = {}
    for name in names:
        raw = (HERE / name).read_bytes()
        ast.parse(raw.decode('utf-8'), filename=name)
        out[name] = {
            'data': base64.b64encode(raw).decode('ascii'),
            'sha256': hashlib.sha256(raw).hexdigest(),
        }
    return out


def main():
    rfiles = encoded(RUNTIME_FILES)
    src = (
        JUMP_DRIVER
        .replace('J_ROOT', repr(ROOT))
        .replace('J_CTR', repr(CTR_NAME))
        .replace('J_COMMITS', repr(COMMITS))
        .replace('J_HOSTS', repr(HOSTS))
        .replace('J_GROUPS', repr(GROUPS_32P))
        .replace('J_SSH_PORTS', repr(SSH_PORTS))
        .replace('J_RFILES', repr(rfiles))
    )
    p = subprocess.run(
        [
            ssh_exe(), '-T',
            '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
            '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
            '-p', '8120', 'root@7.221.134.132', 'python3 -B -',
        ],
        input=src,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=3460,
    )
    if p.returncode != 0:
        err = (p.stderr or '')[-1500:]
        out = (p.stdout or '')[-1500:]
        sys.stderr.write(f'Jump failed rc={p.returncode}: {err} | stdout={out}\n')
        return 1
    res = json.loads(p.stdout)
    # Pull ONLY the 3 retained trace ZIPs per branch (6 total) to Green PC
    pulled = []
    for case in res.get('cases', []):
        bdir = LOCAL_TRACE_DIR / case['branch']
        bdir.mkdir(parents=True, exist_ok=True)
        for tr in case.get('selected_traces', []):
            rpath = tr['retained_jump_zip']
            dst = bdir / Path(rpath).name
            sp = subprocess.run(
                [scp_exe(), '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                 '-P', '8120', f'root@7.221.134.132:{rpath}', str(dst)],
                capture_output=True, text=True, timeout=60,
            )
            assert sp.returncode == 0, f'scp {rpath} failed: {(sp.stderr or "")[-400:]}'
            got_sha = hashlib.sha256(dst.read_bytes()).hexdigest()
            assert got_sha == tr['trace_zip_sha256'], f'SHA mismatch on {dst}'
            tr['green_pc_zip'] = str(dst)
            pulled.append(str(dst))
    res['green_pc_pulled_zips'] = pulled
    raw_out = json.dumps(res)
    if len(raw_out.encode('utf-8')) > 58000:
        for case in res.get('cases', []):
            for tr in case.get('selected_traces', []):
                tr.pop('families', None)
        raw_out = json.dumps(res)
    print(raw_out)
    return 0 if res.get('pass_') else 1


if __name__ == '__main__':
    raise SystemExit(main())
