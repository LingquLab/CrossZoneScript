"""BS256 EP32 balanced MTE: correctness first, then three rotated performance runs."""
import datetime
import json
from pathlib import Path
import shlex
import time

import controller
from node_preload import PIN

ROOT = Path('/home/cyj/combine32-compare')
RECIPE = ROOT / 'routepreload1215/recipe'
REPORT = ROOT / 'routepreload1215/reports/run01'


def configurations():
    result = []
    for variant in ('preload', 'original', 'sentinel'):
        result.append((variant, 'profile', 0))
    variants = ('original', 'sentinel', 'preload')
    for repeat in range(3):
        for variant in variants[repeat:] + variants[:repeat]:
            result.append((variant, 'perf', repeat + 1))
    cases = []
    for sequence, (variant, phase, repeat) in enumerate(result, 1):
        prefix = 'pr3' if variant == 'original' else 'sentinel'
        label = dict(original='org', sentinel='old', preload='new')[variant]
        name = f'{prefix}-32p-bs256-routepreload1215-{label}-{phase}{repeat}-mte'
        cases.append(dict(case=name, variant=variant, phase=phase, repeat=repeat, backend='mte', bs=256,
                          port=62500 + sequence, domain=1800 + sequence))
    return cases


def main():
    REPORT.mkdir(parents=True, exist_ok=True)
    start = REPORT / 'start.json'
    expected = dict(candidate_revision=PIN, cases=configurations())
    if start.exists():
        assert json.loads(start.read_text()) == expected, 'PRELOAD_BATCH_IDENTITY_MISMATCH'
    else:
        start.write_text(json.dumps(expected, indent=2))
    progress = REPORT / 'progress.json'
    completed = json.loads(progress.read_text()) if progress.exists() else []
    assert len({row['case'] for row in completed}) == len(completed)
    deadline = time.monotonic() + 3600
    for config in configurations():
        case = config['case']
        cached = next((row for row in completed if row['case'] == case), None)
        if not cached:
            remaining = deadline - time.monotonic()
            if remaining < 750:
                print(json.dumps(dict(stage='PRELOAD_BOUNDED_BATCH_STOP', next_case=case, completed=completed)), flush=True)
                return 3
            states, ready = controller.wait_idle(min(600, int(remaining - 700)), 15, REPORT / 'idle-monitor.json', 30)
            (REPORT / (case + '-idle.json')).write_text(json.dumps(states, indent=2))
            if not ready:
                print(json.dumps(dict(stage='WAITING_FOR_IDLE', case=case, nodes=states)), flush=True)
                return 3

        def one(node):
            params = dict(config, rank=node - 65)
            option = '--verify-json' if cached else '--config-json'
            code, out, err = controller.remote(node, 'python3 ' + str(RECIPE / 'node_preload.py') + ' ' + option + ' ' + shlex.quote(json.dumps(params)))
            suffix = '-verify.log' if cached else '.log'
            (REPORT / (case + f'-node{node}' + suffix)).write_text(out + '\n' + err)
            receipts = [json.loads(line) for line in out.splitlines() if line.startswith('{')]
            if len(receipts) != 1:
                return dict(exit_code=code or 1, status='INVALID_NODE_RECEIPT')
            row = receipts[0]
            assert row.get('exit_code', 1) == code
            return row

        nodes = controller.collect_parallel(one)
        (REPORT / (case + '-results.json')).write_text(json.dumps(nodes, indent=2))
        if not all(row.get('status') == 'PASS' and row['exit_code'] == 0 for row in nodes):
            print(json.dumps(dict(stage='PRELOAD_CASE_FAILED', case=case, nodes=nodes)), flush=True)
            return 1
        assert all(row['revision'] == PIN and row['variant'] == config['variant'] for row in nodes)
        if cached:
            print(json.dumps(dict(cached, reused=True)), flush=True)
            continue
        summary = dict(config, ranks=sum(row['ranks'] for row in nodes),
                       traces=sum(row['phase_traces'] for row in nodes),
                       output_checked=all(row['output_checked'] for row in nodes), candidate_revision=PIN)
        assert summary['ranks'] == 32
        if config['phase'] == 'profile':
            assert all(row['checked_iterations_per_rank'] == 3 for row in nodes)
        completed.append(summary)
        temporary = progress.with_suffix('.json.part')
        temporary.write_text(json.dumps(completed, indent=2))
        temporary.replace(progress)
        print(json.dumps(summary), flush=True)
    assert len(completed) == 12
    (REPORT / 'complete.json').write_text(json.dumps(dict(cases=completed, candidate_revision=PIN,
        finished=datetime.datetime.now(datetime.timezone.utc).isoformat()), indent=2))
    print(json.dumps(dict(stage='PRELOAD_TESTS_COMPLETE', executions=12, performance_runs=9, profiling_cases=3,
                          profiled_ranks=96, candidate_revision=PIN)), flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(stage='PRELOAD_CONTROLLER_ERROR', error=type(error).__name__, detail=str(error)[:300])), flush=True)
        raise SystemExit(1)
