"""One M128 BS256 performance run, all128 placement and a 300-second wait budget."""
from datetime import datetime, timezone
import fcntl
import hashlib
import itertools
import json
from pathlib import Path
import time

import global_occupancy
import run_server as runner
from constants import COMMITS

ROOT = Path(__file__).resolve().parent.parent


def placement(groups, snapshot):
    idle = {n['host'] for n in snapshot['environments'] if n['all_idle']}
    pairs = [(a, b) for a, b in itertools.combinations(groups, 2)
             if len(set(groups[a] + groups[b])) == 8]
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
        assert ready['pass_'] and ready['commits'] == COMMITS and ready['world'] == 64
        for name, digest in ready['runtime_hashes'].items():
            assert hashlib.sha256((ROOT / 'runtime' / name).read_bytes()).hexdigest() == digest, name
        with (ROOT / 'once.json').open('x') as f:
            json.dump(dict(started_at_utc=datetime.now(timezone.utc).isoformat(), bs=256), f)
        groups = ready['prepared_groups']
        state = dict(stage='ready', pass_=False, commits=COMMITS, world=64,
                     bs=256, cases=[], occupancy_scope_devices=128,
                     source_modified=False, runtime_jit_compilation=False,
                     resource_wait_timeout_seconds=300, resource_poll_interval_seconds=10,
                     resource_wait_used_seconds=0, placement_changes=[])

        def save():
            state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
            tmp = ROOT / 'benchmark-state.tmp'
            tmp.write_text(json.dumps(state, indent=2))
            tmp.replace(ROOT / 'benchmark-state.json')

        runner.controller.occupancy = lambda: global_occupancy.inspect_devices(runner.controller.HOSTS)
        original_acquire = runner.protocol.acquire

        def acquire(clients, active, callback):
            original_occupancy = runner.controller.occupancy

            def inspect():
                snap = original_occupancy()
                pair, hosts, available = placement(groups, snap)
                if not snap['safe_to_use'] and available and hosts != runner.controller.HOSTS:
                    active['placement_change_requested'] = dict(groups=pair, hosts=hosts)
                    callback()
                    raise ResourcePlacementChanged('An alternative prepared 64P placement is idle before RUN')
                return snap

            runner.controller.occupancy = inspect
            try:
                return original_acquire(clients, active, callback)
            finally:
                runner.controller.occupancy = original_occupancy

        runner.protocol.acquire = acquire
        prepared = list(dict.fromkeys(h for hosts in groups.values() for h in hosts))
        save()
        while True:
            runner.controller.HOSTS = prepared
            snapshot = runner.controller.occupancy()
            pair, hosts, _ = placement(groups, snapshot)
            state.update(selected_groups=pair, selected_hosts=hosts)
            runner.controller.HOSTS = hosts
            save()
            succeeded = runner.run_case(state, 'm128', 256, 'baseline', save)
            active = state['active_case']
            if succeeded:
                state['cases'][-1].update(selected_groups=pair, selected_hosts=hosts)
                state.update(stage='benchmark_complete', pass_=True)
                break
            if (active.get('error_type') == 'ResourcePlacementChanged'
                    and not active.get('test_started') and not active.get('run_signal_at_utc')
                    and not active.get('cleanup_error') and len(active.get('cleanup', [])) == 8
                    and all(not n['active_task_processes'] for n in active['cleanup'])
                    and state['resource_wait_used_seconds'] < 300):
                state['placement_changes'].append(active)
                continue
            break
        save()
        result = {k: state[k] for k in ['stage', 'pass_', 'commits', 'world', 'bs',
            'cases', 'selected_groups', 'selected_hosts', 'active_case',
            'resource_wait_timeout_seconds', 'resource_wait_used_seconds', 'occupancy_scope_devices']}
        active = state['active_case']
        if state['pass_']:
            assert len(state['cases']) == 1 and state['cases'][0]['validated_rank_count'] == 64
            assert len(active['cleanup']) == 8 and not any(n['active_task_processes'] for n in active['cleanup'])
            polls = json.loads((ROOT / 'runtime' / (active['run_id'] + '-resource-polls.json')).read_text())
            assert polls and all(p['summary']['devices'] == 128 for p in polls)
            result['every_resource_poll_devices'] = 128
            result['resource_poll_count'] = len(polls)
        print(json.dumps(result))
        return 0 if state['pass_'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
