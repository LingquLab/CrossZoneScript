"""绿区下载固定候选，构建四节点，复测两版并保存逐rank的原始profiling。"""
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
from node_tilexr_reduce1216 import PIN, PINS, TARGET
from preload_build import base, download, OPTS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1216_tilexr_reduce')
REMOTE = PurePosixPath('/home/cyj/combine32-compare/tilexr1216/recipe')
FILES = ('node_tilexr_reduce1216.py', 'tilexr_reduce1216_controller.py',
         'node_build.py', 'node_case.py', 'make_bench.py', 'controller.py')
SOURCE_BRANCH = 'codex/megamoe-sentinel-tilexr-reduce'
NODE_BUILD_SCRIPT = 'node_tilexr_reduce1216.py'


def relay(command, log, timeout, source=None):
    result = sp.run([*base(), command], input=source, capture_output=True, text=True, timeout=timeout)
    log.write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:
        print(json.dumps(row, separators=(',', ':')), flush=True)
    return result.returncode, rows


def build():
    archive, manifest = download(PIN, SOURCE_BRANCH, OUTPUT)
    names = FILES + ('candidate.tar', 'candidate-source.json')
    bundle = OUTPUT / 'build-recipe.tar'
    with tarfile.open(bundle, 'w') as tar:
        for name in FILES:
            tar.add(Path(__file__).with_name(name), arcname=name)
        tar.add(archive, arcname='candidate.tar')
        tar.add(manifest, arcname='candidate-source.json')
    extract = 'import pathlib,sys,tarfile,shutil;root=pathlib.Path(' + repr(str(REMOTE)) + ');root.mkdir(parents=True,exist_ok=True)\n'
    extract += "with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:\n for member in tar:\n  assert member.isfile() and member.name in " + repr(names) + "\n  with tar.extractfile(member) as src,(root/member.name).open('wb') as dst:shutil.copyfileobj(src,dst)\n"
    with bundle.open('rb') as stream:
        result = sp.run([*base(), 'python3 -c ' + shlex.quote(extract)], stdin=stream, capture_output=True, timeout=120)
    assert result.returncode == 0, 'TILEXR_REDUCE_BASTION_TRANSFER_FAILED'
    with bundle.open('rb') as stream:
        result = sp.run([*base(), 'cat > ' + str(REMOTE / 'bundle.tar')], stdin=stream, capture_output=True, timeout=120)
    assert result.returncode == 0, 'TILEXR_REDUCE_RELAY_TRANSFER_FAILED'
    remote = 'import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    remote += 'opts=' + repr(OPTS) + '\nextract=' + repr(extract) + '\nrecipe=' + repr(str(REMOTE)) + '\nnode_script=' + repr(NODE_BUILD_SCRIPT) + '\n'
    remote += '''def one(node):
 log=pathlib.Path(recipe)/('node'+str(node)+'-build.log')
 command='python3 -c '+shlex.quote(extract)+' && python3 '+recipe+'/'+node_script+' --build'
 with (pathlib.Path(recipe)/'bundle.tar').open('rb') as stream,log.open('wb') as out:
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=stream,stdout=out,stderr=sp.STDOUT,timeout=1100)
 rows=[json.loads(line) for line in log.read_text(errors='replace').splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=result.returncode,evidence=rows[-3:])
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
print(json.dumps(dict(stage='TILEXR_REDUCE_FOUR_NODE_BUILD',nodes=rows)),flush=True)
raise SystemExit(0 if all(row['exit_code']==0 and any(item.get('stage')=='TILEXR_REDUCE_BUILD_READY' for item in row['evidence']) for row in rows) else 1)
'''
    code, rows = relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'), OUTPUT / 'build-relay.log', 1150, remote)
    assert len(rows) == 1 and len(rows[0]['nodes']) == 4, 'INVALID_BUILD_RECEIPT'
    if code:
        messages = [str(row['node']) + ': ' + str(row['evidence'])[:450] for row in rows[0]['nodes'] if row['exit_code']]
        print('TILEXR_REDUCE_BUILD_FAILED', '; '.join(messages)[:2000], file=sys.stderr)
        return code
    assert all(next(item for item in row['evidence'] if item.get('stage')=='TILEXR_REDUCE_BUILD_READY')['revision']==PIN for row in rows[0]['nodes'])
    (OUTPUT / 'build-receipt.json').write_text(json.dumps(rows[0], indent=2), encoding='utf-8')
    return 0


def execute():
    saved = json.loads((OUTPUT / 'build-receipt.json').read_text())
    assert len(saved['nodes']) == 4 and all(row['exit_code']==0 for row in saved['nodes'])
    assert all(any(item.get('stage')=='TILEXR_REDUCE_BUILD_READY' and item['revision']==PIN
        for item in row['evidence']) for row in saved['nodes'])
    for number in range(1, 100):
        log = OUTPUT / f'benchmark-relay-{number:02d}.log'
        if not log.exists():
            break
    else:
        raise RuntimeError('BENCHMARK_LOG_LIMIT')
    code, rows = relay('python3 ' + str(REMOTE / 'tilexr_reduce1216_controller.py'), log, 3750)
    completed = [row for row in rows if row.get('ranks')==32]
    if code not in (0, 3):
        errors = []
        for row in rows:
            if row.get('stage') == 'TILEXR_REDUCE_CASE_FAILED':
                errors += [str(node.get('node')) + ': ' + node.get('status', 'FAIL') + ' ' +
                           '; '.join(node.get('diagnostics', [node.get('detail', '')])[:2]) for node in row['nodes']]
            elif row.get('stage') == 'TILEXR_REDUCE_CONTROLLER_ERROR':
                errors.append(str(row))
        print('TILEXR_REDUCE_TEST_FAILED', '; '.join(errors)[:2200], file=sys.stderr)
    return code, completed


def export(completed, cold_validation=None):
    selected = [row for row in completed if row['phase'] in ('perf', 'profile')]
    if not selected:
        return None
    for number in range(1, 100):
        raw = OUTPUT / 'raw' / f'export{number:02d}'
        if not raw.exists():
            break
    else:
        raise RuntimeError('EXPORT_LIMIT')
    params = dict(export_id=f'tilexr1216-{number:02d}', cases=[row['case'] for row in selected],
        output_dir=str(raw), recipe_subdir='tilexr1216/recipe', convert=False,
        source_variants={'original': 'original', 'sentinel': TARGET})
    args = OUTPUT / 'collect-args.json'
    args.write_text(json.dumps(params), encoding='utf-8')
    previous = sys.argv
    try:
        sys.argv = ['collect.py', '--args-file', str(args)]
        assert collect.main() == 0
    finally:
        sys.argv = previous
    plan = json.loads((raw / 'meta/benchmark-plan.json').read_text())
    assert plan['revisions']==PINS and plan['routing']=='balanced'
    assert plan['generated']['bench.py']=='08038a7bdd56a2a2e8e876e75f7766d0be2b0ecead26241806994df3088bc56f'
    for variant, pin in PINS.items():
        assert json.loads((raw / 'meta' / (variant+'-build-source.json')).read_text())['original_revision']==pin
    performance, profiles = [], []
    for case in selected:
        directory = raw / 'cases' / case['case']
        names = json.loads((raw / ('meta/phase-names-'+case['variant']+'.json')).read_text())
        if case['phase']=='perf':
            performance.append(dict(native_trace.convert_case(directory, raw, names), repeat=case['repeat']))
            continue
        dest = OUTPUT / ('bs256_mte_org' if case['variant']=='original' else 'bs256_mte_sentinel')
        dest.mkdir(exist_ok=True)
        ranks, _ = native_trace.case_info(directory)
        files = []
        rank_bins.ROOT = raw
        for rank, (path, records) in sorted(ranks.items()):
            assert len(records)==3 and records[-1]['mismatch']==records[-1]['nan']==records[-1]['tail_mismatch']==0
            npy = path.with_name(f'rank{rank:02d}-phase.npy')
            info = json.loads(npy.with_suffix('.json').read_text())
            assert info['complete'] and info['dropped']==0 and info['clock_alignment']==records[-1]['alignment']
            binary, metadata = native_trace.binary(npy, info)
            files.append(rank_bins.convert_rank(binary, metadata, names, rank,
                dest / f'rank{rank:02d}.bin', dest / f'rank{rank:02d}.json'))
        assert len(files)==32
        assert {p.name for p in dest.iterdir()}=={f'rank{rank:02d}.{ext}' for rank in range(32) for ext in ('bin','json')}
        profiles.append(dict(variant=case['variant'], revision=PINS[case['variant']], folder=str(dest), ranks=32,
            output_check='PASS: original final profiling iteration', files=files))
    aggregates = []
    for variant in PINS:
        runs = [row for row in performance if row['variant']==variant]
        if not runs:
            continue
        samples = [value for row in runs for value in row['round_max_us']]
        aggregates.append(dict(variant=variant, revision=PINS[variant], runs=len(runs), samples=len(samples),
            p50_us=statistics.median(samples), p95_us=native_trace.percentile(samples,.95),
            repeat_p50_us=[row['p50_us'] for row in runs]))
    summary = dict(revisions=PINS, bs=256, ep=32, backend='mte', routing='balanced', mode='LL1 combine-only',
        performance=aggregates, per_run=performance, profiling=profiles,
        correctness=[row for row in completed if row['phase']=='correctness'], raw=str(raw),
        metric='maximum rank latency per round; pooled across three alternating runs',
        synthetic_events=0, aic_threads=32, aiv_threads=64, thread_order='numeric ascending')
    if cold_validation is not None:
        assert cold_validation['sentinel_cold_status']=='FAIL' and cold_validation['original_cold_status']=='PASS'
        summary.update(cold_validation=cold_validation, candidate_acceptance='FAIL: Sentinel cold correctness unresolved')
    if len(aggregates)==2:
        by_variant = {row['variant']: row['p50_us'] for row in aggregates}
        summary['speedup'] = by_variant['original']/by_variant['sentinel']
        summary['latency_reduction_percent'] = 100*(1-by_variant['sentinel']/by_variant['original'])
    (OUTPUT / 'summary.json').write_text(json.dumps(summary, indent=2)+'\n', encoding='utf-8')
    report = ['BS256 EP32 MTE balanced Combine', '', '性能与正式profiling使用原始benchmark；独立正确性用例逐轮检查四轮及两个bank。', '']
    if cold_validation is not None:
        report += ['独立冷启动校验：org 通过，旧、新 Sentinel 均失败。以下测量沿用原 warmup；冷启动问题未修复，候选版本正确性验收失败。', '']
    report += [f"{row['variant']}: p50 {row['p50_us']:.3f} us, p95 {row['p95_us']:.3f} us, {row['runs']} runs" for row in aggregates]
    report += ['', '每个case文件夹直接包含32对rank bin/json；AIC/AIV分开，编号递增，时间为rank-local，无合并或补造事件。']
    (OUTPUT / 'REPORT.md').write_text('\n'.join(report)+'\n', encoding='utf-8')
    print(json.dumps(dict(stage='TILEXR_REDUCE_RESULTS', root=str(OUTPUT), revisions=PINS,
        performance=aggregates, speedup=summary.get('speedup'), latency_reduction_percent=summary.get('latency_reduction_percent'),
        profiling_cases=len(profiles), bin_files=32*len(profiles), json_files=32*len(profiles),
        cold_correctness=summary.get('cold_validation'),candidate_acceptance=summary.get('candidate_acceptance'))), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path)
    args = parser.parse_args()
    params = json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params) <= {'phase', 'idle_attempts'}
    phase = params.get('phase', 'all')
    assert phase in ('all', 'build', 'run')
    idle_attempts = params.get('idle_attempts', 1)
    assert isinstance(idle_attempts, int) and 1 <= idle_attempts <= 5
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if phase in ('all', 'build'):
        code = build()
        if code or phase=='build':
            return code
    for _ in range(idle_attempts):
        code, completed = execute()
        # 只继续已明确返回的资源等待或批次上限；任何执行失败立即返回。
        if code != 3:
            break
    summary = export(completed)
    if code==3:
        print(json.dumps(dict(stage='TILEXR_REDUCE_WAITING_OR_BATCH_LIMIT', completed_runs=len(completed), root=str(OUTPUT))), flush=True)
        return 0
    if code:
        return code
    assert summary and len(completed)==10 and len(summary['profiling'])==2
    assert len(summary['performance'])==2 and all(row['runs']==3 and row['samples']==90 for row in summary['performance'])
    assert len(summary['correctness'])==2
    rank_bins.ROOT, rank_bins.OUTPUT = OUTPUT, OUTPUT
    from reparse_core_tracks import check_edge
    check_edge(expected_cases=2)
    print(json.dumps(dict(stage='TILEXR_REDUCE_COMPLETE', root=str(OUTPUT), revisions=PINS,
        performance_cases=6, profiling_cases=2, correctness_cases=2, bin_files=64, json_files=64,
        aic_threads=32, aiv_threads=64, numeric_order=True)), flush=True)
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print('TILEXR_REDUCE_ERROR', type(error).__name__, str(error)[:500], file=sys.stderr)
        raise SystemExit(1)
