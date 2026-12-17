"""64P BS256 dual-group-m128-v5 (eb24db4) Pod-C baseline + fast/P50/slowest profiling with host flock."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import common

LOCAL_TRACE_DIR = Path(r'D:\7_server_check\crose-zone\dual-v5-eb24db4-64p-bs256-20261217')

RUN_PODC_JUMP = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import shlex
import statistics
import subprocess
import time

ROOT = Path('/dev/shm/dual-v5-eb24db4-64p-bs256-20261217')
RUNTIME = ROOT / 'runtime'
CTR_NAME = 'megamoe_hzy_p257'
COMMIT = 'eb24db44d71f2222e7d6a5dd562357c73a589482'
HOSTS = ['7.248.102.' + str(i) for i in range(57, 65)]
GROUPS = ['C32-57-58-59-60', 'C32-61-62-63-64']
WAIT_TIMEOUT_SECONDS = 1800
POLL_INTERVAL_SECONDS = 5
STABLE_RECHECK_SECONDS = 3
MAX_ATTEMPTS_PER_MODE = 4
CLEAN_MAX_US = 2000.0

HOST_LOCK_RUNNER = r"""import datetime, fcntl, os, re, select, subprocess, sys
mode, run_id, node, master_addr, port, ctr, launch_py = sys.argv[1:8]
lock = open('/tmp/megamoe-eight-npu.lock', 'a+')
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    print('LOCK_BUSY', flush=True)
    raise SystemExit(75)
lock.seek(0)
lock.truncate()
lock.write('owner=hzy pid={} run_id={} mode={} started={}\n'.format(
    os.getpid(), run_id, mode, datetime.datetime.now(datetime.timezone.utc).isoformat()
))
lock.flush()
p = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=12)
in_proc = False
busy = 0
for ln in (p.stdout or '').splitlines():
    if 'Process id' in ln and 'Process name' in ln:
        in_proc = True
        continue
    if in_proc and ln.startswith('|') and 'No running processes' not in ln:
        if re.match(r'^\|\s*\d+\s+\d+\s+\|\s*\d+\s+\|', ln):
            busy += 1
if p.returncode != 0 or busy > 0:
    print('NPU_BUSY {}'.format(busy), flush=True)
    raise SystemExit(75)
print('LOCK_READY', flush=True)
rlist, _, _ = select.select([sys.stdin], [], [], 30)
if not rlist or sys.stdin.readline().strip() != 'RUN':
    raise SystemExit(76)
inner = (
    '. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && '
    'exec python3 -B ' + ' '.join(
        [launch_py, mode, run_id, node, master_addr, port]
    )
)
proc = subprocess.run(['docker', 'exec', ctr, 'bash', '-c', inner])
raise SystemExit(proc.returncode)
"""


def ssh_prefix(host, tty_disable=True):
    cmd = ['ssh']
    if tty_disable:
        cmd.append('-T')
    cmd += ['-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8', 'root@' + host]
    return cmd


def scp_from(host, src, dst):
    cmd = ['scp', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
           'root@{}:{}'.format(host, src), str(dst)]
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)


def ssh_json(host, source, timeout=30):
    p = subprocess.run(
        ssh_prefix(host, tty_disable=True) + ['python3 -B -'],
        input=source, capture_output=True, text=True, timeout=timeout,
    )
    assert p.returncode == 0, 'ssh {} failed: {}'.format(host, (p.stderr or '')[-700:])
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
    assert p.returncode in (0, 1, 3), 'check-npu-status.sh failed rc={}'.format(p.returncode)
    snap = json.loads(p.stdout)
    assert snap['summary']['devices'] == 128
    idle_hosts = set(snap.get('idle_whole_hosts', []))
    pod_idle = {
        pod: {'idle': info['idle'], 'total': info['hosts'] * 8, 'idle_hosts': len(info['idle_hosts'])}
        for pod, info in snap.get('pod_summary', {}).items()
    }
    return snap, idle_hosts, pod_idle


def pick_free_port(master_host):
    code = (
        'import json, socket\n'
        'for port in range(38100, 38250):\n'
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


def try_acquire_all_and_launch(mode, run_id, port):
    master_addr = HOSTS[0]
    launch_py = str(RUNTIME / 'launch.py')
    procs = []
    for node, host in enumerate(HOSTS):
        remote_cmd = (
            'python3 -B -c ' + shlex.quote(HOST_LOCK_RUNNER) + ' '
            + shlex.join([mode, run_id, str(node), master_addr, str(port), CTR_NAME, launch_py])
        )
        p = subprocess.Popen(
            ssh_prefix(host, tty_disable=True) + [remote_cmd],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        procs.append((host, p))

    def read_ready(item):
        host, p = item
        try:
            line = p.stdout.readline().strip()
            return host, line
        except Exception as exc:
            return host, 'ERR:' + str(exc)

    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(read_ready, procs))

    if all(st == 'LOCK_READY' for _, st in statuses):
        for _, p in procs:
            try:
                p.stdin.write('RUN\n')
                p.stdin.flush()
                p.stdin.close()
                p.stdin = None
            except Exception:
                pass
        return True, [p for _, p in procs], {}

    bad = {h: st for h, st in statuses if st != 'LOCK_READY'}
    for _, p in procs:
        try:
            if p.stdin:
                p.stdin.close()
        except Exception:
            pass
        try:
            p.terminate()
        except Exception:
            pass
    for _, p in procs:
        try:
            p.wait(timeout=5)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
    return False, [], bad


def wait_and_launch(mode, run_id, deadline, state, save):
    started = time.monotonic()
    last_claim_check = 0.0
    allow_podc = True
    while True:
        now = time.monotonic()
        if now - last_claim_check >= 15.0:
            allow_podc = not podc_claimed()
            last_claim_check = now
        _, idle_hosts, pod_idle = poll_all_128p()
        lock_bad = {}
        if allow_podc and set(HOSTS) <= idle_hosts:
            time.sleep(STABLE_RECHECK_SECONDS)
            _, idle_hosts2, pod_idle2 = poll_all_128p()
            if set(HOSTS) <= idle_hosts2:
                port = pick_free_port(HOSTS[0])
                ok, clients, lock_bad = try_acquire_all_and_launch(mode, run_id, port)
                if ok:
                    return port, clients, round(time.monotonic() - started, 1)
            pod_idle = pod_idle2

        rem = deadline - time.monotonic()
        state['active_wait_used_seconds'] = round(WAIT_TIMEOUT_SECONDS - max(0.0, rem), 1)
        state['podc_claimed'] = (not allow_podc)
        state['last_pod_idle'] = pod_idle
        if lock_bad:
            state['last_lock_reject'] = lock_bad
        save()
        if rem <= 0:
            raise RuntimeError(
                'No idle locked Pod-C within {}s for {}; podc_claimed={}, last_pod_idle={}, lock_bad={}'.format(
                    WAIT_TIMEOUT_SECONDS, mode, not allow_podc, pod_idle, lock_bad
                )
            )
        time.sleep(min(POLL_INTERVAL_SECONDS, max(0.0, rem)))


def collect_node(host, node, run_id):
    probe = (
        'import json, pathlib\n'
        'root = pathlib.Path(' + repr(str(ROOT)) + ')\n'
        'folder = root / "results" / ' + repr(run_id) + '\n'
        'rows = []\n'
        'for rank in range(' + str(node * 8) + ', ' + str((node + 1) * 8) + '):\n'
        '    p = folder / ("rank{:04d}.json".format(rank))\n'
        '    if p.is_file():\n'
        '        rows.append(json.loads(p.read_text()))\n'
        'p = folder / "node' + str(node) + '-worker.log"\n'
        'errors = []\n'
        'if p.is_file():\n'
        '    for line in p.read_text(errors="replace").splitlines():\n'
        '        if any(k in line for k in ["Error:", "error:", "AssertionError", "compilation disabled", "Exception"]):\n'
        '            errors.append(line[-400:])\n'
        '            if len(errors) >= 6:\n'
        '                break\n'
        'print(json.dumps(dict(rows=rows, errors=errors, log=str(p))))\n'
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


def compact_rank_profile(label, r, selected_dir):
    host = HOSTS[r['rank'] // 8]
    prof = r['profile']
    dst_name = '{}_rank{:04d}_profile.zip'.format(label, r['rank'])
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
        retained_jump_zip=str(dst_path),
        trace_zip_bytes=r['trace_zip_bytes'],
        trace_zip_sha256=r['trace_zip_sha256'],
    )


def summarize(mode, rows, run_id):
    assert len(rows) == 64 and {r['rank'] for r in rows} == set(range(64)), 'Incomplete ranks: {}'.format(len(rows))
    assert all(
        r.get('pass_') and r.get('world') == 64 and r.get('commit') == COMMIT
        and r.get('output_verified_after_measurement') for r in rows
    ), 'Not all 64 ranks passed'
    rows = sorted(rows, key=lambda r: r['rank'])
    refs = [s['reference_cycle'] for s in rows[0]['clock_samples']]
    assert len(refs) == 50 and all([s['reference_cycle'] for s in r['clock_samples']] == refs for r in rows)
    assert all(len(r['durations_us']) == 50 and r['verified_aligned_launches'] == 106 for r in rows)
    rounds = [max(r['durations_us'][i] for r in rows) for i in range(50)]
    st = stats(rounds)
    if st['max_us'] >= CLEAN_MAX_US or st['p95_us'] >= 1000.0:
        raise ValueError('contaminated_preemption: max_us={}, p95_us={}, min_us={}'.format(
            st['max_us'], st['p95_us'], st['min_us']
        ))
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
        metrics=st,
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
        out['selected_traces'] = [compact_rank_profile(lbl, r, selected_dir) for lbl, r in picks]
        out['rank_latency_spread_us'] = dict(
            fast_rank=ordered[0]['rank'], fast_mean_us=ordered[0]['mean_duration_us'],
            p50_rank=ordered[len(ordered) // 2]['rank'], p50_mean_us=ordered[len(ordered) // 2]['mean_duration_us'],
            slowest_rank=ordered[-1]['rank'], slowest_mean_us=ordered[-1]['mean_duration_us'],
        )
    return out


once_tag = 'r1'
modes_plan = ['baseline', 'profile']
with open('/tmp/dual-v5-eb24db4-64p-podc-r1.lock', 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    offline = json.loads((ROOT / 'offline-state.json').read_text())
    assert offline['pass_'] and offline['podc_ready'] and offline['commit'] == COMMIT

    with (ROOT / 'once-64p-{}.json'.format(once_tag)).open('x') as f:
        json.dump(dict(started_at_utc=datetime.now(timezone.utc).isoformat(), plan=modes_plan, tag=once_tag, commit=COMMIT), f)

    state = dict(
        stage='starting',
        pass_=False,
        commit=COMMIT,
        world=64,
        bs=256,
        pod='Pod-C',
        union_sync='v5',
        combine_urma=True,
        dispatch_urma=False,
        host_lock='/tmp/megamoe-eight-npu.lock',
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
            deadline = max(global_deadline, time.monotonic() + 600) if state['cases'] else global_deadline
            for attempt in range(1, MAX_ATTEMPTS_PER_MODE + 1):
                run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-dual_v5-eb24db4-podc-{}-{}-a{}'.format(mode, once_tag, attempt)
                state.update(stage='waiting_{}_a{}'.format(mode, attempt), active_mode=mode, active_run_id=run_id)
                save()
                port, clients, wait_sec = wait_and_launch(mode, run_id, deadline, state, save)
                state.update(stage='running_{}_a{}'.format(mode, attempt), selected_groups=GROUPS, selected_hosts=HOSTS, master_port=port)
                save()

                def wait_client(proc):
                    out, err = proc.communicate(timeout=660)
                    return dict(exit_code=proc.returncode, stdout_tail=out.splitlines()[-2:], stderr_tail=err.splitlines()[-2:])

                with ThreadPoolExecutor(max_workers=8) as pool:
                    exits = list(pool.map(wait_client, clients))
                with ThreadPoolExecutor(max_workers=8) as pool:
                    nodes = list(pool.map(lambda item: collect_node(item[1], item[0], run_id), enumerate(HOSTS)))
                node_errors = [n['errors'] for n in nodes if n['errors']]
                rows = [row for node in nodes for row in node['rows']]
                if all(e['exit_code'] == 0 for e in exits):
                    try:
                        res = summarize(mode, rows, run_id)
                        res.update(run_id=run_id, attempt=attempt, selected_groups=GROUPS, selected_hosts=HOSTS, wait_seconds=wait_sec)
                        state['cases'].append(res)
                        save()
                        mode_done = True
                        break
                    except Exception as exc:
                        last_err = 'summarize failed: {}: {}'.format(type(exc).__name__, str(exc)[:400])
                else:
                    last_err = 'exits={} errors={}'.format([e['exit_code'] for e in exits], str(node_errors)[:500])
                state['attempts'].append(dict(mode=mode, attempt=attempt, run_id=run_id, groups=GROUPS, error=last_err))
                save()
                if attempt < MAX_ATTEMPTS_PER_MODE and time.monotonic() < deadline - 15:
                    time.sleep(15)
                else:
                    break
            if not mode_done:
                raise RuntimeError('{} failed after attempts: {}'.format(mode, last_err))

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


def scp_exe():
    p = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/scp.exe'
    return str(p) if p.is_file() else (shutil.which('scp') or 'scp')


def main():
    result = common.jump(RUN_PODC_JUMP, 3460)
    pulled = []
    for case in result.get('cases', []):
        for tr in case.get('selected_traces', []):
            LOCAL_TRACE_DIR.mkdir(parents=True, exist_ok=True)
            rpath = tr['retained_jump_zip']
            dst = LOCAL_TRACE_DIR / Path(rpath).name
            sp = subprocess.run(
                [scp_exe(), '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                 '-P', '8120', 'root@7.221.134.132:' + rpath, str(dst)],
                capture_output=True, text=True, timeout=60,
            )
            assert sp.returncode == 0, 'scp {} failed: {}'.format(rpath, (sp.stderr or '')[-400:])
            got_sha = hashlib.sha256(dst.read_bytes()).hexdigest()
            assert got_sha == tr['trace_zip_sha256'], 'SHA mismatch on {}'.format(dst)
            tr['green_pc_zip'] = str(dst)
            pulled.append(str(dst))
    result['green_pc_pulled_zips'] = pulled
    raw_out = json.dumps(result)
    if len(raw_out.encode('utf-8')) > 58000:
        for case in result.get('cases', []):
            for tr in case.get('selected_traces', []):
                tr.pop('families', None)
        raw_out = json.dumps(result)
    print(raw_out)
    return 0 if result.get('pass_') else 1


if __name__ == '__main__':
    raise SystemExit(main())
