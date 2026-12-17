"""Run and export a fresh 10+30 performance comparison, without old samples."""
import argparse
import json
from pathlib import Path
import shlex
import statistics
import sys

import collect
import native_trace
import tilexr1216_ep16 as driver
from analyze_cachefix_ep16 import stats
from pushonly_patch1217 import PINS, TARGETS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1217_pushonly_retest03_ep16')
REMOTE = '/home/cyj/combine32-compare/pushonly1217ram/ep16/recipe'
REPORT = '/home/cyj/combine32-compare/pushonly1217ram/ep16/reports/retest03'


def progress():
    program = 'import json,pathlib\np=pathlib.Path(' + repr(REPORT) + ')\n'
    program += 'print(json.dumps(dict(completed=json.loads((p/"progress.json").read_text()) if (p/"progress.json").exists() else [],nodes=json.loads((p/"nodes.json").read_text()) if (p/"nodes.json").exists() else None)))\n'
    code, rows = driver.relay('python3 -c ' + shlex.quote(program), timeout=45, label='progress')
    assert code == 0 and len(rows) == 1
    (OUTPUT / 'progress.json').write_text(json.dumps(rows[0], indent=2), encoding='utf-8')
    return rows[0]


def export(saved):
    assert len(saved['completed']) == 3 and len(saved['nodes']) == 2
    assert {row['variant'] for row in saved['completed']} == set(PINS)
    raw = next(OUTPUT / 'raw' / f'export{index:02d}' for index in range(1, 100)
               if not (OUTPUT / 'raw' / f'export{index:02d}').exists())
    request = OUTPUT / 'collect-args.json'
    request.write_text(json.dumps(dict(export_id='pushonly-retest03-' + raw.name[-2:],
        cases=[row['case'] for row in saved['completed']], nodes=saved['nodes'], world_size=16,
        output_dir=str(raw), recipe_subdir='pushonly1217ram/ep16/recipe', source_variants=TARGETS, convert=False)))
    previous = sys.argv
    try:
        sys.argv = ['collect.py', '--args-file', str(request)]
        assert collect.main() == 0
    finally:
        sys.argv = previous
    plan = json.loads((raw / 'meta/benchmark-plan.json').read_text())
    assert plan['revisions'] == PINS and plan['world_size'] == 16 and plan['bs'] == 256
    assert (plan['hidden'], plan['intermediate'], plan['experts'], plan['topk'], plan['shared']) == (5120, 2304, 384, 6, 1)
    assert plan['backend'] == 'mte' and plan['routing'] == 'balanced'
    performance, runs = [], []
    for case in saved['completed']:
        variant = case['variant']
        assert case['phase'] == 'perf' and case['revision'] == PINS[variant]
        manifest = json.loads((raw / 'meta' / (variant + '-build-source.json')).read_text())
        assert manifest['original_revision'] == PINS[variant] and manifest['push_only_diagnostic']
        directory = raw / 'cases' / case['case']
        ranks, _ = native_trace.case_info(directory, world_size=16)
        clock_errors, per_rank = [], []
        for rank, (_, records) in ranks.items():
            assert len(records) == 40 and [row['round'] for row in records] == list(range(40))
            assert all(row['push_only'] and not row['profiled'] and not row['payload_checked']
                       and not row['output_checked'] and not row['urma'] for row in records)
            assert sum(row['measured'] for row in records) == 30
            for row in records:
                model = row['alignment']
                assert model['release_cycle'] >= model['reference_cycle'] and model['error_bound_cycles'] >= 0
                clock_errors.append(model['error_bound_cycles'] / 1000)
            measured = [row['duration_us'] for row in records if row['measured']]
            per_rank.append(dict(rank=rank, p50_us=statistics.median(measured), p95_us=native_trace.percentile(measured, .95)))
        for index in range(40):
            assert len({records[index]['alignment']['reference_cycle'] for _, records in ranks.values()}) == 1
        names = json.loads((raw / 'meta' / ('phase-names-' + variant + '.json')).read_text())
        run = native_trace.convert_case(directory, raw, names, world_size=16)
        assert run['samples'] == 30
        runs.append(dict(run, variant=variant))
        performance.append(dict(variant=variant, revision=PINS[variant], runs=1, warmups=10, samples=30,
            p50_us=run['p50_us'], p95_us=run['p95_us'], mean_us=run['mean_us'], stddev_us=run['stddev_us'],
            per_rank=per_rank, calibration_error_us=stats(clock_errors), aligned_launch_rounds=40))
    summary = dict(stage='PUSH_ONLY_RETEST03_COMPLETE', revisions=PINS, nodes=saved['nodes'], ep=16, bs=256,
        hidden=5120, intermediate=2304, experts=384, topk=6, shared=1, dtype='BF16', backend='mte',
        routing='balanced', push_only=True, performance=performance, per_run=runs, raw=str(raw), preparation=plan,
        metric='30 measured rounds after 10 warmups; maximum latency of all 16 ranks in each round; one independent process group per version')
    (OUTPUT / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    report = ['EP16 BS256 H5120 TopK6 MTE push-only fresh performance test', '',
        'One independent EP16 process group per version, 10 warmups plus 30 timed rounds.',
        'Phase trace and timed-round payload readback disabled; clock alignment retained every round.',
        'Every sample is the maximum duration over all 16 ranks. Old batches are excluded.', '']
    report += [f"{row['variant']}: P50 {row['p50_us']:.3f} us; P95 {row['p95_us']:.3f} us; 30 samples" for row in performance]
    (OUTPUT / 'REPORT.md').write_text('\n'.join(report) + '\n', encoding='utf-8')
    print(json.dumps({key: summary[key] for key in ('stage', 'revisions', 'nodes', 'ep', 'bs', 'hidden', 'topk', 'backend', 'performance', 'raw')}, separators=(',', ':')), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path)
    args = parser.parse_args()
    params = json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params) <= {'phase'}
    phase = params.get('phase', 'run')
    assert phase in ('run', 'export')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    driver.OUTPUT = OUTPUT
    if phase == 'run':
        files = {name: Path(__file__).with_name(name).read_text()
                 for name in ('pushonly_perf1217_controller.py', 'pushonly_retest03_controller.py')}
        deployment = 'from pathlib import Path\nroot=Path(' + repr(REMOTE) + ')\nfiles=' + repr(files) + '\n'
        deployment += 'for name,text in files.items():\n p=root/name\n assert not p.exists() or p.read_text()==text\n p.write_text(text)\n'
        deployment += 'print(\'{"stage":"PUSH_ONLY_RETEST03_CONTROLLER_READY"}\')\n'
        code, rows = driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
                                  source=deployment, timeout=45, label='deploy')
        assert code == 0 and len(rows) == 1
        code, rows = driver.relay('python3 ' + REMOTE + '/pushonly_retest03_controller.py', timeout=3400, label='run')
        saved = progress()
        if code:
            print(json.dumps(dict(stage='PUSH_ONLY_RETEST03_INCOMPLETE', exit_code=code,
                                  completed_cases=len(saved['completed']), nodes=saved['nodes'])), flush=True)
            return code
    else:
        saved = progress()
    export(saved)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print('PUSH_ONLY_RETEST03_ERROR ' + type(error).__name__ + ': ' + str(error)[:240], file=sys.stderr)
        raise SystemExit(1)
