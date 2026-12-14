"""Run one BS group: fast-start performance, m128 performance, native profiling."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import shlex
import subprocess
import sys
import time

from constants import ROOT as ASSET_ROOT, COMMITS
import controller
from failure_kind import classify
import prestart_protocol as protocol

ROOT = Path(__file__).parent
ASSETS = Path(ASSET_ROOT)


def compact(case):
    result = {key: case[key] for key in ['branch', 'commit', 'bs', 'mode', 'run_id', 'validated_rank_count',
        'correctness', 'metrics', 'aggregate_tokens_per_second', 'clock_alignment', 'fast_start_enabled',
        'default_fast_start'] if key in case}
    for key in ['trace_rank_count', 'trace_iteration', 'total_native_events', 'trace_zip_total_bytes',
                'family_summary', 'fixed_timer_50_rounds', 'observed_fast_packets_final_round', 'native_reference_details']:
        if key in case:
            result[key] = case[key]
    return result


def comparison(cases, bs):
    by_key = {(c['branch'], c['mode']): c for c in cases if c['bs'] == bs}
    if not all(key in by_key for key in [('m128', 'baseline'), ('faststart', 'baseline')]):
        return None
    baseline = by_key['m128', 'baseline']['metrics']['mean_us']
    candidate = by_key['faststart', 'baseline']['metrics']['mean_us']
    result = dict(bs=bs, baseline_commit=COMMITS['m128'], candidate_commit=COMMITS['faststart'],
                  m128_mean_us=baseline, faststart_mean_us=candidate, speedup=baseline/candidate,
                  candidate_latency_change_percent=(candidate/baseline-1)*100,
                  semantics='Whole branch/backend comparison; both performance runs have timer disabled.')
    if ('faststart', 'profile') in by_key:
        result['profile_mean_us'] = by_key['faststart', 'profile']['metrics']['mean_us']
        result['profile_vs_timer_off_percent'] = (result['profile_mean_us']/candidate-1)*100
    return result


def run_case(state, branch, bs, mode, save):
    run = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + f'-{branch}-bs{bs}-{mode}-prestarted'
    active = dict(run_id=run, branch=branch, bs=bs, mode=mode, stage='prestarting_cpu_workers',
                  commit=COMMITS[branch], cpu_ready_rank_count=0)
    state['active_case'] = active
    state['stage'] = 'group_running'
    save()
    clients = []
    succeeded = False
    try:
        protocol.cleanup()
        for node, host in enumerate(controller.HOSTS):
            remote = shlex.join(['python3', '-B', str(ROOT / 'lease.py'), branch, str(bs), mode, run, str(node), '37915'])
            clients.append(subprocess.Popen(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no',
                '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
                'root@'+host, remote], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        with ThreadPoolExecutor(max_workers=8) as pool:
            markers = list(pool.map(lambda proc: protocol.line(proc, 270), clients))
        assert markers == ['CPU_READY'] * 8, 'Not all 64 CPU workers ready without NPU initialization'
        active.update(stage='waiting_resources', cpu_ready_rank_count=64,
                      cpu_ready_at_utc=datetime.now(timezone.utc).isoformat())
        save()
        remaining = 1800 - state['resource_wait_used_seconds']
        assert remaining > 0, '30-minute group resource waiting budget exhausted'
        protocol.WAIT_SECONDS = remaining
        began = time.monotonic()
        try:
            protocol.acquire(clients, active, save)
        finally:
            state['resource_wait_used_seconds'] += time.monotonic() - began
        active.update(stage='running', test_started=True)
        save()
        with ThreadPoolExecutor(max_workers=8) as pool:
            exits = list(pool.map(protocol.wait_lease, clients))
        active['lease_exits'] = exits
        with ThreadPoolExecutor(max_workers=8) as pool:
            nodes = list(pool.map(lambda item: controller.collect(item[1], item[0], run), enumerate(controller.HOSTS)))
        for node, result in zip(nodes, exits):
            node['exit_code'] = result['exit_code']
        records = ROOT / (run + '-records.json')
        records.write_text(json.dumps(nodes, indent=2))
        active.update(rank_records=str(records), classification=classify(nodes), rank_count=sum(len(n['rows']) for n in nodes),
            aborts=[dict(host=host, abort=node['abort_request']) for host, node in zip(controller.HOSTS, nodes) if node.get('abort_request')])
        assert all(item['exit_code'] == 0 for item in exits), 'Worker failure; stop group and preserve logs'
        result = controller.summarize([row for node in nodes for row in node['rows']], branch, bs, mode)
        result.update(run_id=run, rank_records=str(records))
        result.pop('round_max_us', None)
        state['cases'].append(result)
        active.update(stage='complete', pass_=True)
        succeeded = True
    except Exception as exc:
        active.update(stage='failed_or_incomplete', pass_=False, error_type=type(exc).__name__, error=str(exc)[-1500:])
        state.update(stage='stopped_case_failure', pass_=False)
        (ASSETS / 'fault-manifest.json').write_text(json.dumps(dict(commits=COMMITS, case=active), indent=2))
    finally:
        for proc in clients:
            if proc.poll() is None:
                try:
                    protocol.send(proc, 'STOP')
                except (BrokenPipeError, OSError, ValueError):
                    pass
        def close(proc):
            if proc.poll() is None:
                proc.communicate(timeout=60)
        try:
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(close, clients))
            active['cleanup'] = protocol.cleanup()
            active['postflight'] = dict(summary=controller.occupancy()['summary'], resources_reserved=False)
        except Exception as exc:
            state.update(stage='cleanup_unconfirmed', pass_=False)
            active['cleanup_error'] = str(exc)[-1000:]
            succeeded = False
        polls = ROOT / 'resource-polls.json'
        if polls.is_file():
            (ROOT / (run + '-resource-polls.json')).write_bytes(polls.read_bytes())
        save()
    return succeeded


def main(bs):
    assert bs in (256, 512, 1024)
    offline = json.loads((ASSETS / 'offline-state.json').read_text())
    assert offline['pass_'] and offline['commits'] == COMMITS
    plan = [('faststart', 'baseline'), ('m128', 'baseline'), ('faststart', 'profile')]
    with open('/tmp/podc-m128-environment-smoke-948612e9.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = ASSETS / 'benchmark-state.json'
        state = json.loads(path.read_text()) if path.is_file() else dict(stage='ready', pass_=False, commits=COMMITS,
            world=64, batch_sizes=[256, 512, 1024], source_modified=False, runtime_jit_compilation=False,
            cases=[], completed_bs=[], comparisons=[])
        assert state['commits'] == COMMITS
        if bs not in state['completed_bs']:
            assert state['stage'] in ('ready', 'group_complete'), 'Previous group requires saved-state recovery; do not replay'
            receipt = ROOT / f'bs{bs}-once-receipt.json'
            assert not receipt.exists(), 'BS group authorization already used; inspect state before retry'
            protocol.cleanup()
            with receipt.open('x') as handle:
                json.dump(dict(bs=bs, commits=COMMITS), handle)
            state.update(active_bs=bs, stage='group_running', pass_=False, resource_wait_used_seconds=0,
                         resource_wait_timeout_seconds=1800, resource_poll_interval_seconds=10)
            def save():
                state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
                path.write_text(json.dumps(state, indent=2))
            save()
            for branch, mode in plan:
                if not run_case(state, branch, bs, mode, save):
                    break
            else:
                state['completed_bs'].append(bs)
                state['comparisons'] = [comparison(state['cases'], value) for value in state['completed_bs']]
                state.update(stage='benchmark_complete' if len(state['completed_bs']) == 3 else 'group_complete', pass_=True)
            save()
        result = {key: state[key] for key in ['stage', 'pass_', 'commits', 'world', 'completed_bs', 'comparisons']}
        result['cases'] = [compact(case) for case in state['cases'] if case['bs'] == bs]
        result['active_case'] = state.get('active_case')
        payload = json.dumps(result)
        assert len(payload.encode()) < 60000
        print(payload)
        return 0 if state['pass_'] else 1


if __name__ == '__main__':
    raise SystemExit(main(int(sys.argv[1])))
