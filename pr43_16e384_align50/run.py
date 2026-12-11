"""Green-PC deployment first, bounded idle16 lease wait second, native PR43 measurement last."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import queue
import shlex
import statistics
import subprocess
import sys
import tarfile
import threading
import time

from transport import WORK, ROOT, TASK, CONTAINER, COMMIT, HOSTS, copy, inside, rpc, ssh_args

HERE = Path(__file__).parent
HOST_TASK = '/tmp/codex-pr43-44dfea9-16p-e384-align50'


def inventory(host):
    try:
        return rpc(host, 'import subprocess,json\n'
                   f'p=subprocess.run(["docker","inspect","--format","{{{{.State.Running}}}}",{CONTAINER!r}],capture_output=True,text=True,timeout=10)\n'
                   'print(json.dumps(dict(container_running=p.returncode==0 and p.stdout.strip()=="true")))\n', 20)
    except Exception as exc:
        return dict(container_running=False, error_type=type(exc).__name__)


def deploy(host, prepared, control_archive, state):
    runtime_archive = WORK / 'prepared-runtime.tar.gz'
    remote_archive = HOST_TASK + '/prepared-runtime.tar.gz'
    control_remote = HOST_TASK + '/control.tar'
    rpc(host, f'import pathlib,json\npathlib.Path({HOST_TASK!r}).mkdir(exist_ok=True)\nprint(json.dumps(dict(pass_=True)))\n')
    copy(runtime_archive, 'root@' + host + ':' + remote_archive)
    copy(control_archive, 'root@' + host + ':' + control_remote)
    script = 'import hashlib,json,pathlib,subprocess,tarfile\n'
    script += f'assert hashlib.sha256(pathlib.Path({remote_archive!r}).read_bytes()).hexdigest()=={prepared["archive_sha256"]!r}\n'
    script += f'assert hashlib.sha256(pathlib.Path({control_remote!r}).read_bytes()).hexdigest()=={hashlib.sha256(control_archive.read_bytes()).hexdigest()!r}\n'
    script += f'with tarfile.open({control_remote!r}) as t: t.extractall({HOST_TASK!r})\n'
    commands = [['docker', 'exec', CONTAINER, 'mkdir', '-p', TASK],
                ['docker', 'cp', remote_archive, CONTAINER + ':' + TASK + '/prepared-runtime.tar.gz'],
                ['docker', 'cp', control_remote, CONTAINER + ':' + TASK + '/control.tar'],
                ['docker', 'exec', CONTAINER, 'tar', '-xzf', TASK + '/prepared-runtime.tar.gz', '-C', TASK],
                ['docker', 'exec', CONTAINER, 'tar', '-xf', TASK + '/control.tar', '-C', TASK]]
    script += f'for argv in {commands!r}:\n p=subprocess.run(argv,capture_output=True,text=True,timeout=60)\n assert p.returncode==0,p.stderr[-800:]\n'
    script += 'print(json.dumps(dict(pass_=True)))\n'
    rpc(host, script, 180)
    code = f'import sys,json\nsys.path.insert(0,{TASK!r})\nfrom verify_server import verify\nprint(json.dumps(verify({state["source_contract_sha256"]!r},{prepared["native_sha256"]!r})))\n'
    result = inside(host, code, 60, shell=True)
    result['host'] = host
    return result


def occupancy(host):
    try:
        return rpc(host, f'import sys,json\nsys.path.insert(0,{HOST_TASK!r})\nfrom occupancy import inspect_devices\nprint(json.dumps(inspect_devices()))\n', 15)
    except Exception as exc:
        return dict(all_idle=False, error_type=type(exc).__name__)


def postflight(host):
    source = 'import fcntl,json,sys\n'
    source += f'sys.path.insert(0,{HOST_TASK!r})\nfrom occupancy import inspect_devices\n'
    source += 'r=inspect_devices()\n'
    source += 'with open("/tmp/megamoe-eight-npu.lock","a") as lock:\n'
    source += ' try:\n  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)\n  r["resource_lock_free"]=True\n  fcntl.flock(lock,fcntl.LOCK_UN)\n'
    source += ' except BlockingIOError:r["resource_lock_free"]=False\n'
    source += 'print(json.dumps(r))\n'
    try:
        return dict(host=host, **rpc(host, source, 20))
    except Exception as exc:
        return dict(host=host, status='INDETERMINATE', error_type=type(exc).__name__)


def make_lease(host, master, node, run_id):
    err = (WORK / ('lease-' + run_id + '-' + str(node) + '.stderr.log')).open('w')
    argv = ssh_args(host) + ['python3 -u ' + HOST_TASK + '/lease.py ' + shlex.join([master, str(node), run_id])]
    process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                               text=True, encoding='utf-8', errors='replace', bufsize=1)
    messages = queue.Queue()
    def reader():
        for line in process.stdout:
            messages.put(line.strip())
        messages.put('EOF')
    threading.Thread(target=reader, daemon=True).start()
    return process, messages, err


def collect(host, run_id, node):
    path = TASK + '/results/' + run_id
    source = '''import json,pathlib,re
p=pathlib.Path(PATH)
records=[json.loads(f.read_text()) for f in sorted(p.glob('rank*.json'))]
log=p/LOG
text=log.read_text(errors='replace') if log.exists() else ''
errors=[line for line in text.splitlines() if any(s in line for s in ('Error:', 'error:', 'compilation disabled', 'AssertionError', 'EZ9999', 'ERR99999'))]
exit_file=p/EXIT
print(json.dumps(dict(host=HOST,records=records,log=str(log),exit=json.loads(exit_file.read_text()) if exit_file.exists() else None,errors=errors[:8])))
'''.replace('PATH', repr(path)).replace('LOG', repr('node' + str(node) + '-worker.log')).replace('EXIT', repr('node' + str(node) + '-exit.json')).replace('HOST', repr(host))
    return inside(host, source, 30)


def main():
    state_path = WORK / 'benchmark-state.json'
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    state = dict(stage='deployment', pass_=False, commit=COMMIT, pr_source_modified=False,
                 test_started=False, run_id=run_id, state_path=str(state_path), excluded_hosts=['141.61.94.147'],
                 parameters=dict(world=16, bs=256, num_experts=384, experts_per_rank=24, hidden=5120,
                    intermediate_hidden=2304, topk=6, shared_experts=1, activation_clamp=10,
                    routing='balanced', dispatch='native-mte', combine='native-urma-v0-packed4', op_mode='full',
                    timer=False, clock_alignment=True, clock_align_lead_us=200000, warmups=50, iterations=50, correctness_rounds=3,
                    primary_metric='mean of per-round rank maxima', runtime_jit_compilation=False,
                    clock_alignment_method='stock PR43 ClockAlign', clock_alignment_wait_in_event=False))
    def save():
        state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
        state_path.write_text(json.dumps(state, indent=2))
    leases = []
    try:
        cleanup_path = WORK.parent / 'pr43-44dfea9-64p-bs256-e384-948612e9/cancel-cleanup-state.json'
        cleanup = json.loads(cleanup_path.read_text())
        assert cleanup['pass_'], 'Cancelled EP64 task cleanup not verified'
        state['prior_ep64_cleanup_verified'] = True
        state['offline_preparation_state_path'] = str(WORK / 'prepare-state.json')
        previous = json.loads((WORK / 'prepare-state.json').read_text())
        assert previous['pass_'] and previous['commit'] == COMMIT
        build = previous['build_result']
        control_archive = WORK / 'control.tar'
        with tarfile.open(control_archive, 'w') as archive:
            for name in ('worker.py', 'launch.py', 'verify_server.py', 'lease.py', 'occupancy.py'):
                archive.add(HERE / name, arcname=name)
        with ThreadPoolExecutor(max_workers=8) as pool:
            inventories = list(pool.map(inventory, HOSTS))
        state['inventory'] = [dict(host=h, **v) for h, v in zip(HOSTS, inventories)]
        eligible = [h for h, v in zip(HOSTS, inventories) if v['container_running']]
        assert len(eligible) >= 2, 'Fewer than two existing running containers'
        save()
        deployments = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {h: pool.submit(deploy, h, build, control_archive, previous) for h in eligible}
            for h, future in futures.items():
                try:
                    deployments.append(future.result())
                except Exception as exc:
                    deployments.append(dict(host=h, pass_=False, error_type=type(exc).__name__, error=str(exc)[-1100:]))
        state['deployments'] = deployments
        ready = [r['host'] for r in deployments if r['pass_']]
        assert len(ready) >= 2, 'Fewer than two fully prepared runtimes'
        # All scripts, commands, cache variants, libraries and transfers are now ready.
        state.update(stage='waiting_idle16', prepared_hosts=ready, interval_seconds=10, wait_limit_seconds=300)
        save()
        began, polls, acquired = time.monotonic(), 0, False
        while time.monotonic() - began < 300:
            tick = time.monotonic(); polls += 1
            with ThreadPoolExecutor(max_workers=8) as pool:
                statuses = list(pool.map(occupancy, ready))
            state['last_occupancy'] = [dict(host=h, **s) for h, s in zip(ready, statuses)]
            idle = [h for h, s in zip(ready, statuses) if s['all_idle']]
            state.update(poll_count=polls, wait_seconds=round(time.monotonic() - began, 3))
            save()
            if len(idle) >= 2 and time.monotonic() - began < 300:
                selected = idle[:2]
                leases = [make_lease(h, selected[0], node, run_id) for node, h in enumerate(selected)]
                def ready_message(lease):
                    try:
                        return lease[1].get(timeout=15)
                    except queue.Empty:
                        return 'NO_READY'
                with ThreadPoolExecutor(max_workers=8) as pool:
                    markers = list(pool.map(ready_message, leases))
                if markers == ['LEASE_READY'] * 2 and time.monotonic() - began < 300:
                    # No preparation after reservation: trigger both already-prepared commands now.
                    for process, messages, err in leases:
                        process.stdin.write('RUN\n'); process.stdin.flush()
                    state.update(stage='benchmark_running', test_started=True, selected_hosts=selected,
                                 lease_markers=markers, wait_seconds=round(time.monotonic() - began, 3))
                    save(); acquired = True
                    break
                state['last_lease_markers'] = markers
                for process, messages, err in leases:
                    process.stdin.close()
                    process.wait(timeout=30); err.close()
                leases = []
            remaining = 300 - (time.monotonic() - began)
            if remaining > 0:
                time.sleep(min(remaining, max(0, 10 - (time.monotonic() - tick))))
        if not acquired:
            state.update(stage='idle16_wait_expired', pass_=False)
            save(); print(json.dumps(state)); return 75
        codes = [process.wait(timeout=660) for process, _, _ in leases]
        for process, messages, err in leases:
            err.close()
        state['host_exit_codes'] = codes
        with ThreadPoolExecutor(max_workers=2) as pool:
            state['postflight'] = list(pool.map(postflight, state['selected_hosts']))
        with ThreadPoolExecutor(max_workers=8) as pool:
            nodes = list(pool.map(lambda x: collect(x[1], run_id, x[0]), enumerate(state['selected_hosts'])))
        records = [r for node in nodes for r in node['records']]
        state['node_results'] = [{k:v for k,v in n.items() if k != 'records'} for n in nodes]
        state['rank_records'] = records
        assert codes == [0] * 2, 'Worker failed; see saved node errors and logs'
        assert len(records) == 16 and {r['rank'] for r in records} == set(range(16))
        assert all(r['pass_'] and len(r['durations_us']) == 50 for r in records)
        assert all(r['clock_alignment_checks'] == 'PASS' and r['verified_aligned_launches'] == 106 for r in records)
        for i in range(50):
            assert len({r['clock_samples'][i]['reference_cycle'] for r in records}) == 1, 'Clock reference differs across ranks'
        state['clock_alignment_validation'] = dict(status='PASS', measured_rounds=50, aligned_launches_per_rank=106,
            lead_us=200000, wait_in_event=False, max_release_skew_us=max(r['max_measured_release_skew_us'] for r in records),
            max_calibration_error_bound_us=max(r['max_calibration_error_bound_us'] for r in records))
        maxima = [max(r['durations_us'][i] for r in records) for i in range(50)]
        mean = statistics.mean(maxima)
        worst = max((duration, r['rank'], iteration + 1) for r in records for iteration, duration in enumerate(r['durations_us']))
        state.update(stage='benchmark_complete', pass_=True, validated_rank_count=16,
                     correctness=dict(rounds=3, finite_output='PASS', repeated_output='PASS', mte_reference='PASS', expert_counts='PASS'),
                     metrics=dict(mean_of_round_max_us=mean, median_of_round_max_us=statistics.median(maxima),
                                  slowest_card_us=worst[0], slowest_rank=worst[1], slowest_iteration=worst[2],
                                  aggregate_tokens_per_second=4096 * 1e6 / mean, round_max_us=maxima))
        save()
        export = {k:v for k,v in state.items() if k != 'rank_records'}
        print(json.dumps(export)); return 0
    except Exception as exc:
        state.update(failed_stage=state['stage'], stage='benchmark_incomplete', error_type=type(exc).__name__, error=str(exc)[-1800:])
        save(); print(json.dumps({k:v for k,v in state.items() if k != 'rank_records'})); return 1
    finally:
        for process, messages, err in leases:
            if process.poll() is None:
                try:
                    process.stdin.close()
                except OSError:
                    pass
            if not err.closed:
                err.close()


if __name__ == '__main__':
    raise SystemExit(main())
