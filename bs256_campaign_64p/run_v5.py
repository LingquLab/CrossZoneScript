"""Run dual-group-m128-v5 (7e9a9c3, union_sync=v5, dispatch_urma=False) 64P BS256 with 15s stability guard."""
import json

import common

RUN_SOURCE = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(ROOT_VALUE)
RUNTIME = ROOT / 'runtime'
sys.path.insert(0, str(RUNTIME))
import controller

BRANCH = BRANCH_VALUE
ONCE_TAG = ONCE_TAG_VALUE
WAIT_TIMEOUT_SECONDS = 1800
POLL_INTERVAL_SECONDS = 10
STABLE_IDLE_SECONDS = 15


def hosts_have_starting_jobs(hosts):
    cmd = "ps -eo comm=,args= | grep -E '^python[0-9.]*[[:space:]]' | grep -E 'torch\\.distributed\\.run|test_mega_moe\\.py|batch_launch\\.py|worker\\.py|vllm\\.entrypoints|mindie_llm' | grep -v grep | head -n 1"
    for h in hosts:
        p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                            'root@' + h, cmd], capture_output=True, text=True, timeout=12)
        if p.returncode == 0 and (p.stdout or '').strip():
            return True
    return False


def acquire_64p_stable(branch, prepared_groups, containers, pod_kind, run_id, state, save):
    started = time.monotonic()
    polls = []
    while True:
        snap, idle_hosts, pod_idle = controller.poll_all_128p()
        polls.append(dict(observed_at_utc=datetime.now(timezone.utc).isoformat(), summary=snap['summary'], pod_idle=pod_idle))
        (ROOT / f'{branch}-resource-polls.json').write_text(json.dumps(polls, indent=2))
        groups, hosts = controller.pick_64p_placement(prepared_groups, idle_hosts)
        if groups is not None and not hosts_have_starting_jobs(hosts):
            time.sleep(STABLE_IDLE_SECONDS)
            snap2, idle_hosts2, pod_idle2 = controller.poll_all_128p()
            polls.append(dict(observed_at_utc=datetime.now(timezone.utc).isoformat(), summary=snap2['summary'], pod_idle=pod_idle2, stability_recheck=True))
            (ROOT / f'{branch}-resource-polls.json').write_text(json.dumps(polls, indent=2))
            if set(hosts) <= idle_hosts2 and not hosts_have_starting_jobs(hosts):
                sub_groups = {g: prepared_groups[g] for g in groups}
                orig_timeout = controller.WAIT_TIMEOUT_SECONDS
                controller.WAIT_TIMEOUT_SECONDS = 25
                try:
                    return controller.acquire_64p(branch, sub_groups, containers, pod_kind, run_id, state, save)
                except RuntimeError:
                    pass
                finally:
                    controller.WAIT_TIMEOUT_SECONDS = orig_timeout
            pod_idle = pod_idle2

        elapsed = time.monotonic() - started
        state['resource_wait_used_seconds'] = round(elapsed, 1)
        state['last_pod_idle'] = pod_idle
        save()
        if elapsed >= WAIT_TIMEOUT_SECONDS:
            raise RuntimeError(f'No stably-idle 64P (C64 or B32+C32) within {WAIT_TIMEOUT_SECONDS}s; last_pod_idle={pod_idle}')
        time.sleep(min(POLL_INTERVAL_SECONDS, max(0.0, WAIT_TIMEOUT_SECONDS - elapsed)))


def main():
    with open(f'/tmp/bs256-campaign-64p-{BRANCH}.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        offline = json.loads((ROOT / 'offline-state.json').read_text())
        assert offline['pass_'] and offline['commits'][BRANCH] == controller.COMMITS[BRANCH] and offline['world'] == 64
        for name, digest in offline['runtime_hashes'].items():
            assert hashlib.sha256((RUNTIME / name).read_bytes()).hexdigest() == digest, f'Runtime hash changed: {name}'

        run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + f'-{BRANCH}-64p-bs256-{ONCE_TAG}'
        with (ROOT / f'once-{BRANCH}-{ONCE_TAG}.json').open('x') as f:
            json.dump(dict(started_at_utc=datetime.now(timezone.utc).isoformat(), run_id=run_id, branch=BRANCH, bs=256, world=64), f)

        state = dict(
            stage='waiting_resources',
            pass_=False,
            branch=BRANCH,
            commit=controller.COMMITS[BRANCH],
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
            tmp = ROOT / f'benchmark-state-{BRANCH}.tmp'
            tmp.write_text(json.dumps(state, indent=2))
            tmp.replace(ROOT / f'benchmark-state-{BRANCH}.json')

        save()
        try:
            groups, hosts, clients, polls = acquire_64p_stable(
                BRANCH, offline['prepared_groups'], offline['containers'], offline['pod_kind'], run_id, state, save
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
                    lambda item: controller.collect_node(item[1], item[0], run_id, offline['containers'][item[1]]),
                    enumerate(hosts),
                ))
            (ROOT / f'{run_id}-records.json').write_text(json.dumps(nodes))
            state['exits'] = exits
            state['node_errors'] = [n['errors'] for n in nodes if n['errors']]
            rows = [row for node in nodes for row in node['rows']]
            assert all(e['exit_code'] == 0 for e in exits), f'Worker failure: exits={exits}, errors={state["node_errors"]}'
            result = controller.summarize(BRANCH, rows)
            state.update(stage='benchmark_complete', pass_=True, result=result)
        except Exception as exc:
            state.update(stage='benchmark_failed_or_incomplete', error_type=type(exc).__name__, error=str(exc)[-1400:])

        try:
            _, _, pod_idle = controller.poll_all_128p()
            state['postflight_pod_idle'] = pod_idle
        except Exception as exc:
            state['postflight_error'] = str(exc)[-300:]

        save()
        print(json.dumps(state))
        return 0 if state['pass_'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
'''.replace('ROOT_VALUE', repr(common.ROOT)).replace('BRANCH_VALUE', repr('dual_v5')).replace('ONCE_TAG_VALUE', repr('r1'))


if __name__ == '__main__':
    result = common.jump(RUN_SOURCE, 2600)
    print(json.dumps(result))
    raise SystemExit(0 if result.get('pass_') else 1)
