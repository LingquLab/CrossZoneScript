"""绿区运行 EP16 迁移测试，并取回逐 rank BIN/JSON。"""
import argparse
import json
from pathlib import Path, PurePosixPath
import shlex
import statistics
import subprocess as sp
import sys
import tarfile

import collect
import native_trace
import rank_bins
from node_tilexr1216_ep16 import PINS, TARGETS
from preload_build import base, OPTS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1216_tilexr_reduce_ep16')
REMOTE = PurePosixPath('/home/cyj/combine32-compare/tilexr1216-ep16/recipe')
FILES = ('node_tilexr1216_ep16.py', 'tilexr1216_ep16_controller.py', 'controller.py',
         'node_tilexr_reduce1216.py', 'node_build.py', 'node_case.py', 'make_bench.py',
         'node_preload_diagnose.py', 'node_preload.py')
NODE_SCRIPT = 'node_tilexr1216_ep16.py'
CONTROLLER_SCRIPT = 'tilexr1216_ep16_controller.py'
EXPORT_PREFIX = 'tilexr1216-ep16'
RECIPE_SUBDIR = 'tilexr1216-ep16/recipe'


def relay(command, source=None, timeout=110, label='relay'):
    log = next(OUTPUT / f'{label}-{number:02d}.log' for number in range(1, 1000)
               if not (OUTPUT / f'{label}-{number:02d}.log').exists())
    result = sp.run([*base(), command], input=source, capture_output=True, text=True, timeout=timeout)
    log.write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:
        print(json.dumps(row, separators=(',', ':')), flush=True)
    return result.returncode, rows


def setup():
    archive = OUTPUT / 'recipe.tar'
    with tarfile.open(archive, 'w') as tar:
        for name in FILES:
            tar.add(Path(__file__).with_name(name), arcname=name)
    extract = 'import pathlib,sys,tarfile,shutil\nroot=pathlib.Path(' + repr(str(REMOTE)) + ')\nroot.mkdir(parents=True,exist_ok=True)\n'
    extract += 'with tarfile.open(fileobj=sys.stdin.buffer,mode="r|") as tar:\n for member in tar:\n  assert member.isfile() and member.name in ' + repr(FILES) + '\n  with tar.extractfile(member) as src,(root/member.name).open("wb") as dst:shutil.copyfileobj(src,dst)\n'
    with archive.open('rb') as stream:
        result = sp.run([*base(), 'python3 -c ' + shlex.quote(extract)], stdin=stream, capture_output=True, timeout=90)
    assert result.returncode == 0, 'EP16_RECIPE_RELAY_FAILED'
    with archive.open('rb') as stream:
        result = sp.run([*base(), 'cat > ' + str(REMOTE / 'recipe.tar')], stdin=stream, capture_output=True, timeout=90)
    assert result.returncode == 0, 'EP16_BUNDLE_RELAY_FAILED'
    program = 'import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    program += 'recipe=' + repr(str(REMOTE)) + '\nextract=' + repr(extract) + '\nopts=' + repr(OPTS) + '\nnode_script=' + repr(NODE_SCRIPT) + '\n'
    program += '''def one(node):
 command='python3 -c '+shlex.quote(extract)+' && python3 '+recipe+'/'+node_script+' --prepare'
 with (pathlib.Path(recipe)/'recipe.tar').open('rb') as stream:
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=stream,capture_output=True,timeout=100)
 out=result.stdout.decode(errors='replace');err=result.stderr.decode(errors='replace')
 (pathlib.Path(recipe)/('setup-node'+str(node)+'.log')).write_text(out+'\\n'+err)
 rows=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=result.returncode,evidence=rows[-1:])
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
print(json.dumps(dict(stage='EP16_FOUR_NODE_RECIPE_READY',nodes=rows)),flush=True)
raise SystemExit(0 if all(row['exit_code']==0 and len(row['evidence'])==1 and row['evidence'][0].get('stage')=='EP16_RECIPE_READY' for row in rows) else 1)
'''
    code, rows = relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'), program, 140, 'setup')
    assert code == 0 and len(rows) == 1, 'EP16_SETUP_FAILED'
    assert all(row['evidence'][0]['revisions'] == PINS for row in rows[0]['nodes'])
    (OUTPUT / 'setup-receipt.json').write_text(json.dumps(rows[0], indent=2), encoding='utf-8')


def progress():
    program = 'import json,pathlib\nroot=pathlib.Path(' + repr(str(REMOTE.parent / 'reports/run01')) + ')\n'
    program += 'progress=root/"progress.json";nodes=root/"nodes.json"\nprint(json.dumps(dict(completed=json.loads(progress.read_text()) if progress.exists() else [],nodes=json.loads(nodes.read_text()) if nodes.exists() else None)))\n'
    result = sp.run([*base(), 'python3 -c ' + shlex.quote(program)], capture_output=True, text=True, timeout=35)
    assert result.returncode == 0, 'EP16_PROGRESS_READ_FAILED'
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert len(rows) == 1
    return rows[0]


def export(saved):
    selected = [row for row in saved['completed'] if row['phase'] in ('profile', 'perf')]
    if not selected:
        return None
    raw = next(OUTPUT / 'raw' / f'export{number:02d}' for number in range(1, 100)
               if not (OUTPUT / 'raw' / f'export{number:02d}').exists())
    number = int(raw.name[-2:])
    args = OUTPUT / 'collect-args.json'
    args.write_text(json.dumps(dict(export_id=f'{EXPORT_PREFIX}-{number:02d}', cases=[row['case'] for row in selected],
        nodes=saved['nodes'], world_size=16, output_dir=str(raw), recipe_subdir=RECIPE_SUBDIR,
        source_variants=TARGETS, convert=False)), encoding='utf-8')
    old = sys.argv
    try:
        sys.argv = ['collect.py', '--args-file', str(args)]
        assert collect.main() == 0
    finally:
        sys.argv = old
    plan = json.loads((raw / 'meta/benchmark-plan.json').read_text())
    assert plan['revisions'] == PINS and plan['world_size'] == 16 and plan['expert_rows'] == 64
    for variant in PINS:
        assert json.loads((raw / 'meta' / (variant + '-build-source.json')).read_text())['original_revision'] == PINS[variant]
    runs, profiles = [], []
    for case in selected:
        directory = raw / 'cases' / case['case']
        names = json.loads((raw / 'meta' / ('phase-names-' + case['variant'] + '.json')).read_text())
        if case['phase'] == 'perf':
            runs.append(dict(native_trace.convert_case(directory, raw, names, world_size=16),
                             variant=case['variant'], revision=PINS[case['variant']], repeat=case['repeat']))
            continue
        dest = OUTPUT / ('bs256_mte_org' if case['variant'] == 'original' else 'bs256_mte_' + case['variant'])
        dest.mkdir(exist_ok=True)
        ranks, _ = native_trace.case_info(directory, world_size=16)
        files = []
        rank_bins.ROOT = raw
        for rank, (path, records) in sorted(ranks.items()):
            assert len(records) == 3 and records[-1]['mismatch'] == records[-1]['nan'] == records[-1]['tail_mismatch'] == 0
            npy = path.with_name(f'rank{rank:02d}-phase.npy')
            info = json.loads(npy.with_suffix('.json').read_text())
            assert info['complete'] and info['dropped'] == 0 and info['clock_alignment'] == records[-1]['alignment']
            binary, metadata = native_trace.binary(npy, info)
            files.append(rank_bins.convert_rank(binary, metadata, names, rank,
                         dest / f'rank{rank:02d}.bin', dest / f'rank{rank:02d}.json'))
        assert len(files) == 16
        assert {path.name for path in dest.iterdir()} == {f'rank{rank:02d}.{ext}' for rank in range(16) for ext in ('bin', 'json')}
        profiles.append(dict(variant=case['variant'], revision=PINS[case['variant']], folder=str(dest), ranks=16,
                             output_check='PASS: final profiling iteration', files=files))
    aggregates = []
    for variant in PINS:
        variant_runs = [row for row in runs if row['variant'] == variant]
        if variant_runs:
            samples = [value for row in variant_runs for value in row['round_max_us']]
            aggregates.append(dict(variant=variant, revision=PINS[variant], runs=len(variant_runs), samples=len(samples),
                p50_us=statistics.median(samples), p95_us=native_trace.percentile(samples, .95),
                repeat_p50_us=[row['p50_us'] for row in variant_runs]))
    summary = dict(revisions=PINS, ep=16, bs=256, backend='mte', nodes=saved['nodes'], routing='balanced',
        performance=aggregates, per_run=runs, profiling=profiles, raw=str(raw),
        correctness=[row for row in saved['completed'] if row['phase'] == 'correctness'],
        aic_threads=32, aiv_threads=64, thread_order='numeric ascending', synthetic_duration_events=0)
    if len(aggregates) == 2 and {row['variant'] for row in aggregates} == {'original', 'sentinel'}:
        values = {row['variant']: row['p50_us'] for row in aggregates}
        summary['speedup'] = values['original'] / values['sentinel']
        summary['latency_reduction_percent'] = 100 * (1-values['sentinel']/values['original'])
    (OUTPUT / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    report = ['BS256 EP16 MTE balanced Combine', '',
        '复用固定源码；原 benchmark 只调整 world_size=16，重新生成路由。独立正确性用例检查四轮和两个 bank。', '']
    report += [f"{row['variant']}: p50 {row['p50_us']:.3f} us, p95 {row['p95_us']:.3f} us, {row['runs']} runs" for row in aggregates]
    report += ['', '每个 case 目录直接保存 16 对 rank BIN/JSON。EP16 结果单独比较，不与 EP32 数值混用。']
    (OUTPUT / 'REPORT.md').write_text('\n'.join(report) + '\n', encoding='utf-8')
    print(json.dumps(dict(stage='EP16_RESULTS_READY', root=str(OUTPUT), nodes=saved['nodes'], revisions=PINS,
        performance=aggregates, profiling_cases=len(profiles), bin_files=16*len(profiles), json_files=16*len(profiles),
        speedup=summary.get('speedup'))), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path)
    args = parser.parse_args()
    params = json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params) <= {'phase'}
    phase = params.get('phase', 'all')
    assert phase in ('all', 'run', 'export')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if phase == 'all':
        setup()
    else:
        receipt = json.loads((OUTPUT / 'setup-receipt.json').read_text())
        assert len(receipt['nodes']) == 4 and all(row['exit_code'] == 0 for row in receipt['nodes'])
    code = 0
    rows = []
    if phase != 'export':
        code, rows = relay('python3 ' + str(REMOTE / CONTROLLER_SCRIPT), timeout=3400, label='benchmark')
        assert code in (0, 1, 3), 'EP16_CONTROLLER_EXECUTION_UNCERTAIN'
    saved = progress()
    (OUTPUT / 'progress.json').write_text(json.dumps(saved, indent=2), encoding='utf-8')
    summary = export(saved)
    if code == 3:
        print(json.dumps(dict(stage='EP16_WAITING_OR_BATCH_LIMIT', completed_runs=len(saved['completed']), root=str(OUTPUT))), flush=True)
        return 0
    if code:
        failures = [row for row in rows if row.get('stage') in ('EP16_CASE_FAILED', 'EP16_CONTROLLER_ERROR')]
        print('EP16_TEST_FAILED ' + json.dumps(failures, separators=(',', ':'))[:2400], file=sys.stderr)
        return code
    variants = len(PINS)
    assert len(saved['completed']) == 5 * variants and summary and len(summary['profiling']) == variants
    assert len(summary['correctness']) == variants
    assert len(summary['performance']) == variants and all(row['runs'] == 3 and row['samples'] == 90 for row in summary['performance'])
    rank_bins.ROOT = rank_bins.OUTPUT = OUTPUT
    from reparse_core_tracks import check_edge
    pattern = '^bs256_mte_(org|' + '|'.join(variant for variant in PINS if variant != 'original') + ')$'
    check_edge(expected_cases=variants, case_pattern=pattern, last_rank=15)
    print(json.dumps(dict(stage='EP16_COMPLETE', nodes=saved['nodes'], root=str(OUTPUT), revisions=PINS,
        correctness_cases=variants, performance_runs=3*variants, profiling_cases=variants,
        bin_files=16*variants, json_files=16*variants,
        aic_threads=32, aiv_threads=64, numeric_order=True)), flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print('EP16_ERROR ' + type(error).__name__ + ': ' + str(error)[:400], file=sys.stderr)
        raise SystemExit(1)
