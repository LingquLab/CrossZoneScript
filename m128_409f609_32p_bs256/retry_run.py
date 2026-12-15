"""Retry 409f609 32P BS256 benchmark with a 20-minute (1200s) 128P polling window."""
import json
import sys

import common

RETRY_SOURCE = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(ROOT_VALUE)
RUNTIME = ROOT / 'runtime'
sys.path.insert(0, str(RUNTIME))
import controller

WAIT_TIMEOUT_SECONDS = 1200
POLL_INTERVAL_SECONDS = 10
controller.WAIT_TIMEOUT_SECONDS = WAIT_TIMEOUT_SECONDS
controller.POLL_INTERVAL_SECONDS = POLL_INTERVAL_SECONDS


def main():
    with open('/tmp/m128-409f609-32p-bs256-run.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        offline = json.loads((ROOT / 'offline-state.json').read_text())
        assert offline['pass_'] and offline['commit'] == controller.COMMIT and offline['world'] == 32
        for name, digest in offline['runtime_hashes'].items():
            assert hashlib.sha256((RUNTIME / name).read_bytes()).hexdigest() == digest, f'Runtime hash changed: {name}'

        # Confirm previous attempt never launched a test before starting a new wait round
        prev = json.loads((ROOT / 'benchmark-state.json').read_text()) if (ROOT / 'benchmark-state.json').is_file() else {}
        assert not prev.get('test_started') and not prev.get('pass_'), 'Previous run already started or passed'

        run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-m128-409f609-32p-bs256-r2'
        with (ROOT / 'retry-once-20m-1.json').open('x') as f:
            json.dump(dict(started_at_utc=datetime.now(timezone.utc).isoformat(), run_id=run_id, bs=256, world=32, wait_seconds=WAIT_TIMEOUT_SECONDS), f)

        state = dict(
            stage='waiting_resources',
            pass_=False,
            commit=controller.COMMIT,
            world=32,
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
            tmp = ROOT / 'benchmark-state.tmp'
            tmp.write_text(json.dumps(state, indent=2))
            tmp.replace(ROOT / 'benchmark-state.json')

        save()
        try:
            group_name, hosts, clients, polls = controller.acquire_32p(
                offline['prepared_groups'], offline['containers'], offline['pod_kind'], run_id, state, save
            )
            state.update(stage='benchmark_running', test_started=True, resource_poll_count=len(polls))
            save()

            def wait_client(proc):
                out, err = proc.communicate(timeout=675)
                return dict(exit_code=proc.returncode, markers=out.splitlines()[-2:], diagnostics=err.splitlines()[-2:])

            with ThreadPoolExecutor(max_workers=4) as pool:
                exits = list(pool.map(wait_client, clients))
            with ThreadPoolExecutor(max_workers=4) as pool:
                nodes = list(pool.map(
                    lambda item: controller.collect_node(item[1], item[0], run_id, offline['containers'][item[1]]),
                    enumerate(hosts),
                ))
            (ROOT / f'{run_id}-records.json').write_text(json.dumps(nodes))
            state['exits'] = exits
            state['node_errors'] = [n['errors'] for n in nodes if n['errors']]
            rows = [row for node in nodes for row in node['rows']]
            assert all(e['exit_code'] == 0 for e in exits), f'Worker failure: exits={exits}, errors={state["node_errors"]}'
            result = controller.summarize(rows)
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
'''.replace('ROOT_VALUE', repr(common.ROOT))


if __name__ == '__main__':
    result = common.jump(RETRY_SOURCE, 2000)
    print(json.dumps(result))
    raise SystemExit(0 if result.get('pass_') else 1)
