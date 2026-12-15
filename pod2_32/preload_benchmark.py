"""Run the approved three-way comparison and bring raw evidence back to green Windows."""
import csv
import json
from pathlib import Path
import shlex
import statistics
import subprocess as sp
import sys
import tarfile

import collect
import native_trace
import rank_bins
from node_preload import PIN
from preload_build import OUTPUT, REMOTE, base

FILES = ('preload_controller.py', 'controller.py', 'node_preload.py', 'node_build.py', 'node_case.py', 'make_bench.py')


def execute():
    assert OUTPUT.is_dir() and json.loads((OUTPUT / 'candidate-source.json').read_text())['revision'] == PIN
    bundle = OUTPUT / 'test-recipe.tar'
    with tarfile.open(bundle, 'w') as tar:
        for name in FILES:
            tar.add(Path(__file__).with_name(name), arcname=name)
    extract = 'import pathlib,sys,tarfile,shutil;root=pathlib.Path(' + repr(str(REMOTE)) + ');root.mkdir(parents=True,exist_ok=True)\n'
    extract += "with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:\n for m in tar:\n  assert m.isfile() and m.name in " + repr(FILES) + "\n  with tar.extractfile(m) as src,(root/m.name).open('wb') as dst:shutil.copyfileobj(src,dst)\n"
    with bundle.open('rb') as source:
        receipt = sp.run([*base(), 'python3 -c ' + shlex.quote(extract)], stdin=source, capture_output=True, timeout=120)
    assert receipt.returncode == 0, 'PRELOAD_TEST_RECIPE_TRANSFER_FAILED'
    with bundle.open('rb') as source:
        receipt = sp.run([*base(), 'cat > ' + str(REMOTE / 'test-recipe.tar')], stdin=source, capture_output=True, timeout=120)
    assert receipt.returncode == 0, 'PRELOAD_TEST_RELAY_TRANSFER_FAILED'
    setup = 'import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    setup += 'extract=' + repr(extract) + '\nrecipe=' + repr(str(REMOTE)) + '\n'
    from preload_build import OPTS
    setup += 'opts=' + repr(OPTS) + '\n'
    setup += '''def one(node):
 with (pathlib.Path(recipe)/'test-recipe.tar').open('rb') as source:
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(extract)],stdin=source,capture_output=True,timeout=100)
 return dict(node=node,exit_code=result.returncode)
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
print(json.dumps(dict(stage='PRELOAD_TEST_RECIPE_READY',nodes=rows)),flush=True)
raise SystemExit(0 if all(row['exit_code']==0 for row in rows) else 1)
'''
    receipt = sp.run([*base(), 'python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())')],
                     input=setup, capture_output=True, text=True, timeout=140)
    (OUTPUT / 'test-setup.log').write_text(receipt.stdout + '\n' + receipt.stderr, encoding='utf-8')
    assert receipt.returncode == 0, 'PRELOAD_NODE_RECIPE_TRANSFER_FAILED'
    run = sp.run([*base(), 'python3 ' + str(REMOTE / 'preload_controller.py')],
                 stdin=sp.DEVNULL, capture_output=True, text=True, timeout=3800)
    # Preserve each receipt; controller progress prevents replay of completed cases.
    for attempt in range(1, 100):
        log = OUTPUT / f'benchmark-relay-{attempt:02d}.log'
        if not log.exists():
            log.write_text(run.stdout + '\n' + run.stderr, encoding='utf-8')
            break
    else:
        raise RuntimeError('PRELOAD_RELAY_LOG_LIMIT')
    rows = [json.loads(line) for line in run.stdout.splitlines() if line.startswith('{')]
    for row in rows:
        print(json.dumps(row, separators=(',', ':')), flush=True)
    if run.returncode not in (0, 3):
        for row in rows:
            if row.get('stage') == 'PRELOAD_CASE_FAILED':
                messages = [str(node.get('node')) + ': ' + str(node.get('detail', node.get('status', ''))) + ' ' +
                            '; '.join(node.get('diagnostics', [])[:2]) for node in row['nodes']]
                print('PRELOAD_TEST_FAILED', row['case'], '; '.join(messages)[:2000], file=sys.stderr)
            elif row.get('stage') == 'PRELOAD_CONTROLLER_ERROR':
                print('PRELOAD_CONTROLLER_FAILED', row.get('error'), row.get('detail'), file=sys.stderr)
        return run.returncode, []
    return run.returncode, [row for row in rows if row.get('ranks') == 32]


def export(completed):
    for attempt in range(1, 100):
        raw = OUTPUT / 'raw' / f'export{attempt:02d}'
        if not raw.exists():
            break
    else:
        raise RuntimeError('PRELOAD_EXPORT_LIMIT')
    params = dict(export_id=f'routepreload1215-{attempt:02d}', cases=[row['case'] for row in completed],
                  output_dir=str(raw), recipe_subdir='routepreload1215/recipe', convert=False)
    args = OUTPUT / 'collect-args.json'
    args.write_text(json.dumps(params), encoding='utf-8')
    previous = sys.argv
    try:
        sys.argv = ['collect.py', '--args-file', str(args)]
        assert collect.main() == 0
    finally:
        sys.argv = previous
    plan = json.loads((raw / 'meta/benchmark-plan.json').read_text())
    assert plan['candidate_revision'] == PIN and plan['routing'] == 'balanced_route_ids, unchanged'
    performance, profiles = [], []
    for case in completed:
        folder = raw / 'cases' / case['case']
        names_variant = 'original' if case['variant'] == 'original' else 'sentinel'
        names = json.loads((raw / ('meta/phase-names-' + names_variant + '.json')).read_text())
        if case['phase'] == 'perf':
            row = native_trace.convert_case(folder, raw, names)
            performance.append(dict(row, variant=case['variant'], repeat=case['repeat']))
            continue
        label = dict(original='org', sentinel='sentinel', preload='preload')[case['variant']]
        dest = OUTPUT / ('bs256_mte_' + label)
        dest.mkdir(exist_ok=True)
        ranks, _ = native_trace.case_info(folder)
        files = []
        rank_bins.ROOT = raw
        for rank, (path, records) in sorted(ranks.items()):
            assert len(records) == 3 and all(row['mismatch'] == row['nan'] == row['tail_mismatch'] == 0 for row in records)
            npy = path.with_name(f'rank{rank:02d}-phase.npy')
            info = json.loads(npy.with_suffix('.json').read_text())
            assert info['complete'] and info['dropped'] == 0 and info['clock_alignment'] == records[-1]['alignment']
            binary, metadata = native_trace.binary(npy, info)
            files.append(rank_bins.convert_rank(binary, metadata, names, rank, dest / f'rank{rank:02d}.bin', dest / f'rank{rank:02d}.json'))
        assert len(files) == 32
        profiles.append(dict(variant=case['variant'], folder=str(dest), ranks=32, output_check='PASS, all three iterations', files=files))
    aggregates = []
    for variant in ('original', 'sentinel', 'preload'):
        runs = [row for row in performance if row['variant'] == variant]
        if not runs:
            continue
        maxima = [value for row in runs for value in row['round_max_us']]
        aggregates.append(dict(variant=variant, runs=len(runs), samples=len(maxima),
                               p50_us=statistics.median(maxima), p95_us=native_trace.percentile(maxima, .95),
                               repeat_p50_us=[row['p50_us'] for row in runs], repeat_p95_us=[row['p95_us'] for row in runs]))
    summary = dict(candidate_revision=PIN, bs=256, ep=32, backend='mte', routing='balanced', mode='LL1 combine-only',
                   metric='maximum rank latency per measured round; pooled across rotated runs',
                   performance=aggregates, per_run=performance, profiling=profiles, raw=str(raw))
    if len(aggregates) == 3:
        by_variant = {row['variant']: row for row in aggregates}
        summary['latency_reduction_percent'] = {baseline: 100 * (1 - by_variant['preload']['p50_us'] / by_variant[baseline]['p50_us'])
                                                for baseline in ('original', 'sentinel')}
    (OUTPUT / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    with (OUTPUT / 'performance-runs.csv').open('w', newline='', encoding='utf-8-sig') as stream:
        columns = ['variant', 'repeat', 'p50_us', 'p95_us', 'mean_us', 'stddev_us', 'samples', 'case']
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(performance)
    print(json.dumps(dict(stage='PRELOAD_RESULTS', root=str(OUTPUT), candidate_revision=PIN, performance=aggregates,
                          latency_reduction_percent=summary.get('latency_reduction_percent'),
                          profiling_cases=len(profiles), bin_files=sum(p['ranks'] for p in profiles),
                          json_files=sum(p['ranks'] for p in profiles)), separators=(',', ':')), flush=True)
    return summary


def main():
    code, completed = execute()
    if code not in (0, 3):
        return code
    summary = export(completed) if completed else None
    if code == 3:
        print(json.dumps(dict(stage='PRELOAD_WAITING_OR_BATCH_LIMIT', completed_runs=len(completed), root=str(OUTPUT))), flush=True)
        return 0
    assert summary and len(completed) == 12 and all(row['runs'] == 3 for row in summary['performance'])
    print(json.dumps(dict(stage='PRELOAD_BENCHMARK_COMPLETE', executions=12, root=str(OUTPUT), revision=PIN)), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
