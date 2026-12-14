"""Resume only a proven pre-kernel resource conflict using the deployed controller."""
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import sys
import time

ASSETS = Path(ASSET_VALUE)
ROOT = ASSETS / 'runtime'
sys.path.insert(0, str(ROOT))
import run_server as server


def eligible(active):
    result = active.get('classification', {})
    return (result.get('kind') == 'resource_conflict' and result.get('retry') is True
        and result.get('kernel_launch_requested') is False
        and result.get('completed_kernel_rank_count') == 0 and not result.get('errors')
        and len(active.get('cleanup', [])) == 8
        and {row['host'] for row in active['cleanup']} == set(server.controller.HOSTS)
        and all(not row['active_task_processes'] for row in active['cleanup']))


def main():
    with open('/tmp/podc-m128-environment-smoke-948612e9.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = ASSETS / 'benchmark-state.json'
        state = json.loads(path.read_text())
        assert state['stage'] == 'stopped_case_failure' and not state['pass_']
        assert state['commits'] == COMMITS_VALUE and set(state['completed_bs']) == {256, 512}
        active = state['active_case']
        assert active['run_id'] == '20261214T065841432901Z-faststart-bs1024-baseline-prestarted'
        assert eligible(active), 'Only a cleaned pre-kernel resource interruption may resume'
        expected = HASHES_VALUE
        for name, digest in expected.items():
            assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest() == digest, name
        ready = json.loads((ASSETS/'offline-state.json').read_text())
        assert ready['pass_'] and ready['commits'] == state['commits']
        server.protocol.cleanup()
        receipt = ROOT/'bs1024-conflict-retry-once.json'
        with receipt.open('x') as handle:
            json.dump(dict(previous_run=active['run_id']), handle)
        history = ASSETS/'state-history'
        history.mkdir(exist_ok=True)
        (history/(active['run_id']+'-benchmark-state.json')).write_bytes(path.read_bytes())
        fault = ASSETS/'fault-manifest.json'
        if fault.is_file():
            (history/(active['run_id']+'-fault-manifest.json')).write_bytes(fault.read_bytes())
        deadline = datetime.fromisoformat(active['cpu_ready_at_utc']) + timedelta(seconds=1800)
        state['resource_retry_deadline_utc'] = deadline.isoformat()
        state['resource_conflict_history'] = [json.loads(json.dumps(active))]
        original_acquire = server.protocol.acquire
        def acquire(clients, current, save):
            remaining = (deadline-datetime.now(timezone.utc)).total_seconds()
            assert remaining > 0, 'Original 30-minute resource window expired'
            server.protocol.WAIT_SECONDS = min(server.protocol.WAIT_SECONDS, remaining)
            return original_acquire(clients, current, save)
        server.protocol.acquire = acquire
        def save():
            state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
            path.write_text(json.dumps(state, indent=2))
        failed = False
        delay = True
        for branch, mode in [('faststart','baseline'),('m128','baseline'),('faststart','profile')]:
            if any(case['branch']==branch and case['bs']==1024 and case['mode']==mode for case in state['cases']):
                continue
            while True:
                if datetime.now(timezone.utc) >= deadline:
                    state.update(stage='stopped_resource_wait_timeout', pass_=False)
                    failed = True
                    break
                if delay:
                    state['stage'] = 'resource_conflict_retry_delay'
                    save()
                    time.sleep(min(30, max(0, (deadline-datetime.now(timezone.utc)).total_seconds())))
                if datetime.now(timezone.utc) >= deadline:
                    state.update(stage='stopped_resource_wait_timeout', pass_=False)
                    failed = True
                    break
                if server.run_case(state, branch, 1024, mode, save):
                    delay = False
                    break
                current = state['active_case']
                if not eligible(current):
                    failed = True
                    break
                server.protocol.cleanup()
                state['resource_conflict_history'].append(json.loads(json.dumps(current)))
                (history/(current['run_id']+'-benchmark-state.json')).write_bytes(path.read_bytes())
                delay = True
            if failed:
                break
        if not failed:
            state['completed_bs'].append(1024)
            state['comparisons'] = [server.comparison(state['cases'], value) for value in state['completed_bs']]
            state.update(stage='benchmark_complete', pass_=True)
        save()
        result = {key:state[key] for key in ['stage','pass_','commits','world','completed_bs','comparisons','resource_retry_deadline_utc']}
        result['cases'] = [server.compact(case) for case in state['cases'] if case['bs']==1024]
        result['active_case'] = state['active_case']
        result['resource_conflict_attempts'] = len(state['resource_conflict_history'])
        payload = json.dumps(result)
        assert len(payload.encode()) < 60000
        print(payload)
        return 0 if state['pass_'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
