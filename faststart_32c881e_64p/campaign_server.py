"""Nine guarded cases; scan all128 and schedule two complete 32P groups."""
from datetime import datetime, timezone
import fcntl
import hashlib
import itertools
import json
from pathlib import Path

import global_occupancy
import run_server as runner
from constants import COMMITS

ROOT = Path(__file__).resolve().parent.parent


def choose(groups, snapshot):
    idle = {n['host'] for n in snapshot['environments'] if n['all_idle']}
    pairs = [p for p in itertools.combinations(groups, 2)
             if len(set(groups[p[0]] + groups[p[1]])) == 8]
    available = [p for p in pairs if set(groups[p[0]] + groups[p[1]]) <= idle]
    candidates = available or pairs
    candidates.sort(key=lambda p: (len({g.split('32', 1)[0] for g in p}), p))
    assert candidates
    pair = candidates[0]
    return list(pair), groups[pair[0]] + groups[pair[1]], bool(available)


class ResourcePlacementChanged(RuntimeError):
    pass


def main():
    with open('/tmp/podc-m128-environment-smoke-948612e9.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ready = json.loads((ROOT / 'offline-state.json').read_text())
        assert ready['pass_'] and ready['commits'] == COMMITS
        for n, h in ready['runtime_hashes'].items():
            assert hashlib.sha256((ROOT / 'runtime' / n).read_bytes()).hexdigest() == h, n
        with (ROOT / 'once.json').open('x') as f:
            json.dump(dict(started_at_utc=datetime.now(timezone.utc).isoformat(), commits=COMMITS), f)
        groups = ready['prepared_groups']
        prepared = list(dict.fromkeys(h for hosts in groups.values() for h in hosts))
        state = dict(stage='ready', pass_=False, commits=COMMITS, world=64,
            batch_sizes=[256, 512, 1024], completed_bs=[], cases=[], comparisons=[],
            occupancy_scope_devices=128, source_modified=False, runtime_jit_compilation=False,
            resource_wait_timeout_seconds=300, resource_poll_interval_seconds=10,
            resource_wait_used_seconds=0, placement_changes=[])

        def save():
            state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
            p = ROOT / 'benchmark-state.tmp'
            p.write_text(json.dumps(state, indent=2));p.replace(ROOT / 'benchmark-state.json')

        runner.controller.occupancy = lambda: global_occupancy.inspect_devices(runner.controller.HOSTS)
        original_acquire = runner.protocol.acquire

        def acquire(clients, active, callback):
            occupancy = runner.controller.occupancy
            def inspect():
                snapshot = occupancy()
                pair, hosts, available = choose(groups, snapshot)
                if not snapshot['safe_to_use'] and available and hosts != runner.controller.HOSTS:
                    active['placement_change_requested'] = dict(groups=pair, hosts=hosts)
                    callback()
                    raise ResourcePlacementChanged('Alternative prepared 64P placement is idle before RUN')
                return snapshot
            runner.controller.occupancy = inspect
            try:return original_acquire(clients, active, callback)
            finally:runner.controller.occupancy = occupancy

        runner.protocol.acquire = acquire
        save()
        stopped = False
        for bs in (256, 512, 1024):
            state.update(active_bs=bs, resource_wait_used_seconds=0)
            for branch, mode in [('faststart', 'baseline'), ('m128', 'baseline'), ('faststart', 'profile')]:
                while True:
                    runner.controller.HOSTS = prepared
                    snapshot = runner.controller.occupancy()
                    pair, hosts, _ = choose(groups, snapshot)
                    runner.controller.HOSTS = hosts
                    state.update(selected_groups=pair, selected_hosts=hosts)
                    save()
                    passed = runner.run_case(state, branch, bs, mode, save)
                    active = state['active_case']
                    if passed:
                        state['cases'][-1].update(selected_groups=pair, selected_hosts=hosts)
                        polls = json.loads((ROOT / 'runtime' / (active['run_id'] + '-resource-polls.json')).read_text())
                        assert polls and all(p['summary']['devices'] == 128 for p in polls)
                        state['cases'][-1].update(every_resource_poll_devices=128, resource_poll_count=len(polls))
                        save();break
                    clean = active.get('cleanup', [])
                    if (active.get('error_type') == 'ResourcePlacementChanged'
                        and not active.get('test_started') and not active.get('run_signal_at_utc')
                        and not active.get('cleanup_error') and len(clean) == 8
                        and all(not n['active_task_processes'] for n in clean)
                        and state['resource_wait_used_seconds'] < 300):
                        state['placement_changes'].append(active);continue
                    stopped = True;break
                if stopped:break
            if stopped:break
            state['completed_bs'].append(bs)
            state['comparisons'] = [runner.comparison(state['cases'], b) for b in state['completed_bs']]
            state.update(stage='group_complete', pass_=True);save()
        if not stopped:
            assert len(state['cases']) == 9 and state['completed_bs'] == [256, 512, 1024]
            state.update(stage='benchmark_complete', pass_=True)
        else:state['pass_'] = False
        save()
        result = {k: state[k] for k in ['stage', 'pass_', 'commits', 'world', 'completed_bs',
            'comparisons', 'active_case', 'occupancy_scope_devices']}
        result['cases'] = [runner.compact(c) | {k:c[k] for k in ['selected_groups','selected_hosts','every_resource_poll_devices','resource_poll_count']} for c in state['cases']]
        # Full native details and rank observations remain in the saved state.
        for c in result['cases']:
            for key in ['native_reference_details', 'family_summary']:
                c.pop(key, None)
        payload = json.dumps(result);assert len(payload.encode()) < 60000
        print(payload)
        return 0 if state['pass_'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
