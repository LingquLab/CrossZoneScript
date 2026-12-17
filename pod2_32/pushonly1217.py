"""Prepare/run/export the authorized three-version EP16 push-only comparison."""
import argparse
import collections
import json
from pathlib import Path, PurePosixPath
import statistics
import sys
import shlex

import collect
import native_trace
import rank_bins
import tilexr1216_ep16 as driver
from analyze_cachefix_ep16 import stats
from pushonly_patch1217 import PINS, TARGETS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1217_pushonly_ram_ep16')
REMOTE = PurePosixPath('/home/cyj/combine32-compare/pushonly1217ram/ep16/recipe')


def configure():
    driver.OUTPUT, driver.REMOTE = OUTPUT, REMOTE
    driver.PINS, driver.TARGETS = PINS, TARGETS
    driver.FILES += ('pushonly_patch1217.py', 'pushonly-expected1217.json',
                     'node_pushonly1217.py', 'pushonly1217_controller.py')
    driver.NODE_SCRIPT = 'node_pushonly1217.py'
    driver.CONTROLLER_SCRIPT = 'pushonly1217_controller.py'
    OUTPUT.mkdir(parents=True, exist_ok=True)


def profile_metrics(directory, raw, names):
    ranks, _ = native_trace.case_info(directory, world_size=16)
    counts, rows, ranks_detail = collections.Counter(), [], []
    origins, offsets = {}, {}
    for rank, (path, records) in sorted(ranks.items()):
        final = records[-1]
        assert final['push_only'] and final['payload_checked'] and final['mismatch'] == final['nan'] == 0
        assert final['reduced_output_untouched'] and not final['output_checked'] and not final['tail_restore_checked']
        meta = json.loads(path.with_name(f'rank{rank:02d}-phase.json').read_text())
        assert meta['complete'] and meta['dropped'] == 0 and meta['clock_alignment'] == final['alignment']
        binary, info = native_trace.binary(path.with_name(f'rank{rank:02d}-phase.npy'), meta)
        decoded = list(native_trace.lanes(binary, info))
        origins[rank] = min(start for _, start, stop, _ in decoded if stop > start)
        offsets[rank] = final['alignment']['offset_cycles']
        for lane, start, stop, events in decoded:
            grouped = collections.defaultdict(list)
            for event in events:
                name = names[str(event[2])]
                counts[name] += 1
                grouped[name].append(event)
            if lane % 3 != 2:
                assert not grouped['CombineIssue'] and not grouped['PushOnlyDrain']
                continue
            aiv = lane // 3 * 2 + 1
            issues, drains = sorted(grouped['CombineIssue']), grouped['PushOnlyDrain']
            assert len(issues) == 48 and all(event[5] == 1 for event in issues)
            assert len(drains) == 1 and drains[0][0] >= issues[-1][1]
            active = sum(end - begin for begin, end, *_ in issues) / 1000
            span = (issues[-1][1] - issues[0][0]) / 1000
            rows.append(dict(rank=rank, aiv=aiv, span_us=span, active_us=active,
                outside_us=span-active, retirement_wait_us=(drains[0][1]-issues[-1][1])/1000,
                push_end=issues[-1][1], retire_end=drains[0][1]))
    assert len(rows) == 512 and counts['CombineIssue'] == 24576 and counts['PushOnlyDrain'] == 512
    for forbidden in ('SentinelProbe', 'ReduceTail', 'ReduceOverlap', 'ReduceRouteLoad', 'ReduceRouteAccumulate'):
        assert counts[forbidden] == 0, 'REDUCE_NOT_DISABLED'
    origin = min(origins[rank] + offsets[rank] for rank in origins)
    for rank in ranks:
        selected = [row for row in rows if row['rank'] == rank]
        ranks_detail.append(dict(rank=rank,
            last_push_end_us=round((max(row['push_end'] for row in selected)+offsets[rank]-origin)/1000, 4),
            last_retirement_end_us=round((max(row['retire_end'] for row in selected)+offsets[rank]-origin)/1000, 4),
            span_us=stats(row['span_us'] for row in selected), active_us=stats(row['active_us'] for row in selected)))
    return dict(captures=1, ranks=16, sender_lanes=512, routed_rows=24576, routed_bytes=251658240,
        event_counts=dict(counts), global_push_end_us=max(row['last_push_end_us'] for row in ranks_detail),
        global_retirement_end_us=max(row['last_retirement_end_us'] for row in ranks_detail),
        sender={key: stats(row[key] for row in rows) for key in ('span_us', 'active_us', 'outside_us', 'retirement_wait_us')},
        ranks_detail=ranks_detail)


def export(saved, profiles_only=False):
    assert len(saved['completed']) == (6 if profiles_only else 15) and len(saved['nodes']) == 2
    raw = next(OUTPUT / 'raw' / f'export{number:02d}' for number in range(1, 100)
               if not (OUTPUT / 'raw' / f'export{number:02d}').exists())
    request = OUTPUT / 'collect-args.json'
    request.write_text(json.dumps(dict(export_id='pushonly1217ram-ep16-' + raw.name[-2:],
        cases=[row['case'] for row in saved['completed']], nodes=saved['nodes'], world_size=16,
        output_dir=str(raw), recipe_subdir='pushonly1217ram/ep16/recipe', source_variants=TARGETS, convert=False)))
    previous = sys.argv
    try:
        sys.argv = ['collect.py', '--args-file', str(request)]
        assert collect.main() == 0
    finally:
        sys.argv = previous
    plan = json.loads((raw / 'meta/benchmark-plan.json').read_text())
    assert plan['revisions'] == PINS and plan['world_size'] == 16
    runs, profiles, correctness = [], [], []
    for variant, pin in PINS.items():
        manifest = json.loads((raw / 'meta' / (variant + '-build-source.json')).read_text())
        assert manifest['original_revision'] == pin and manifest['push_only_diagnostic']
    for case in saved['completed']:
        variant = case['variant']
        directory = raw / 'cases' / case['case']
        names = json.loads((raw / 'meta' / ('phase-names-' + variant + '.json')).read_text())
        ranks, _ = native_trace.case_info(directory, world_size=16)
        if case['phase'] == 'perf':
            result = native_trace.convert_case(directory, raw, names, world_size=16)
            runs.append(dict(result, variant=variant, repeat=case['repeat']))
            continue
        if case['phase'] == 'correctness':
            for _, records in ranks.values():
                assert len(records) == 4 and all(row['payload_checked'] and row['mismatch'] == row['nan'] == 0
                    and row['reduced_output_untouched'] and not row['profiled'] for row in records)
            correctness.append(dict(variant=variant, ranks=16, checked_iterations_per_rank=4,
                                    payload_checked=True, reduced_output_checked=False))
            continue
        destination = OUTPUT / ('bs256_mte_org' if variant == 'original' else 'bs256_mte_' + variant)
        destination.mkdir(exist_ok=True)
        files = []
        rank_bins.ROOT = raw
        for rank, (path, records) in sorted(ranks.items()):
            assert len(records) == 3 and records[-1]['payload_checked']
            npy = path.with_name(f'rank{rank:02d}-phase.npy')
            info = json.loads(npy.with_suffix('.json').read_text())
            binary, metadata = native_trace.binary(npy, info)
            files.append(rank_bins.convert_rank(binary, metadata, names, rank,
                destination / f'rank{rank:02d}.bin', destination / f'rank{rank:02d}.json'))
        assert len(files) == 16 and len(list(destination.glob('rank*.bin'))) == len(list(destination.glob('rank*.json'))) == 16
        profiles.append(dict(variant=variant, revision=PINS[variant], folder=str(destination), files=files,
                             metrics=profile_metrics(directory, raw, names)))
    aggregates = []
    for variant, pin in PINS.items():
        selected = [row for row in runs if row['variant'] == variant]
        samples = [value for row in selected for value in row['round_max_us']]
        if profiles_only:
            assert not selected and not samples
            continue
        assert len(selected) == 3 and len(samples) == 90
        aggregates.append(dict(variant=variant, revision=pin, runs=3, samples=90,
            p50_us=statistics.median(samples), p95_us=native_trace.percentile(samples, .95),
            repeat_p50_us=[row['p50_us'] for row in selected]))
    assert len(profiles) == len(correctness) == 3
    summary = dict(revisions=PINS, nodes=saved['nodes'], ep=16, bs=256, backend='mte', routing='balanced',
        push_only=True, performance_complete=not profiles_only, performance=aggregates, per_run=runs, profiling=profiles, correctness=correctness,
        raw=str(raw), preparation=plan,
        metric='kernel latency: per-round maximum of all 16 ranks; 3 independent processes x 30 measured rounds',
        semantics='Original publication and cleanup retained; compare PushOnlyDrain separately from complete-kernel latency')
    (OUTPUT / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    report = ['EP16 BS256 MTE three-version push-only diagnostic', '',
        'Derived snapshots retain the original push loops, layouts, bank choice, publication and cleanup.',
        'Both final reduce calls are skipped; PushOnlyDrain records local MTE3 retirement.',
        'All variants reset the active routed bank outside timing before every launch.',
        'Correctness checks all routed payload elements; reduced output and sentinel restore are not expected.', '']
    report += [f"{row['variant']}: P50 {row['p50_us']:.3f} us; P95 {row['p95_us']:.3f} us" for row in aggregates]
    (OUTPUT / 'REPORT.md').write_text('\n'.join(report) + '\n', encoding='utf-8')
    rank_bins.ROOT = rank_bins.OUTPUT = OUTPUT
    from reparse_core_tracks import check_edge
    if not profiles_only:
        check_edge(expected_cases=3, case_pattern='^bs256_mte_(org|fused|tokenmajor)$', last_rank=15)
    print(json.dumps(dict(stage='PUSH_ONLY_PROFILES_READY' if profiles_only else 'PUSH_ONLY_EP16_COMPLETE', root=str(OUTPUT), nodes=saved['nodes'],
        revisions=PINS, performance=aggregates, profiling=[dict(variant=row['variant'], **row['metrics']) for row in profiles],
        correctness=correctness, bin_files=48, json_files=48, raw=str(raw)), separators=(',', ':')), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path)
    args = parser.parse_args()
    params = json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params) <= {'phase'}
    phase = params.get('phase', 'prepare')
    assert phase in ('prepare', 'run', 'run_perf', 'export', 'status', 'export_profiles')
    configure()
    if phase == 'status':
        program = '''import json,pathlib
root=pathlib.Path('/home/cyj/combine32-compare/pushonly1217ram/ep16/reports/run01')
if (root.parent/'perf02/controller-state.json').is_file():root=root.parent/'perf02'
def read(name,default):
 try:return json.loads((root/name).read_text())
 except FileNotFoundError:return default
 except json.JSONDecodeError:return default
state=read('controller-state.json',{})
pid=state.get('pid')
process=pathlib.Path('/proc')/str(pid)/'cmdline'
running=isinstance(pid,int) and process.is_file() and any(name in process.read_bytes() for name in (b'pushonly1217_controller.py',b'pushonly_perf1217_controller.py'))
completed=read('progress.json',[])
idle=read('idle.json',{})
print(json.dumps(dict(stage='PUSH_ONLY_RAM_LIVE_STATUS',controller_state=state,controller_process_matches=running,
 report=root.name,
 nodes=read('nodes.json',None),completed_cases=len(completed),
 completed=[{key:row[key] for key in ('variant','phase','repeat','ranks') if key in row} for row in completed],
 last_idle_check={key:idle[key] for key in ('checked_at','candidate_nodes','ready','stable_seconds') if key in idle})),flush=True)
'''
        code, rows = driver.relay('python3 -c ' + shlex.quote(program), timeout=45, label='live-status')
        assert code == 0 and len(rows) == 1, 'LIVE_STATUS_QUERY_FAILED'
        return 0
    if phase == 'prepare':
        driver.setup()
        return 0
    receipt = json.loads((OUTPUT / 'setup-receipt.json').read_text())
    assert len(receipt['nodes']) == 4 and all(row['exit_code'] == 0 for row in receipt['nodes'])
    if phase == 'run_perf':
        source = Path(__file__).with_name('pushonly_perf1217_controller.py').read_text()
        deployment = 'from pathlib import Path\np=Path(' + repr(str(REMOTE / 'pushonly_perf1217_controller.py')) + ')\n'
        deployment += 'text=' + repr(source) + '\nassert not p.exists() or p.read_text()==text\np.write_text(text)\n'
        deployment += 'print(' + repr('{"stage":"PUSH_ONLY_PERF_CONTROLLER_READY"}') + ')\n'
        code, rows = driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
                                  source=deployment, timeout=45, label='perf-deploy')
        assert code == 0 and len(rows) == 1
        code, rows = driver.relay('python3 ' + str(REMOTE / 'pushonly_perf1217_controller.py'),
                                  timeout=3400, label='perf-only')
        progress_program = 'import json,pathlib\np=pathlib.Path(' + repr(str(REMOTE.parent / 'reports/perf02')) + ')\n'
        progress_program += 'print(json.dumps(dict(completed=json.loads((p/"progress.json").read_text()) if (p/"progress.json").exists() else [],nodes=json.loads((p/"nodes.json").read_text()) if (p/"nodes.json").exists() else None)))\n'
        progress_code, saved_rows = driver.relay('python3 -c ' + shlex.quote(progress_program), timeout=45, label='perf-progress')
        assert progress_code == 0 and len(saved_rows) == 1
        saved = saved_rows[0]
        (OUTPUT / 'performance-progress.json').write_text(json.dumps(saved, indent=2), encoding='utf-8')
        if code:
            print(json.dumps(dict(stage='PUSH_ONLY_PERFORMANCE_INCOMPLETE', exit_code=code,
                                  completed_cases=len(saved['completed']), nodes=saved['nodes'])), flush=True)
            return code
        original = driver.progress()
        assert len(original['completed']) == 6 and len(saved['completed']) == 9
        assert original['nodes'] == saved['nodes'] == [65, 66]
        combined = dict(nodes=original['nodes'], completed=original['completed'] + saved['completed'])
        assert len({row['case'] for row in combined['completed']}) == 15
        (OUTPUT / 'combined-progress.json').write_text(json.dumps(combined, indent=2), encoding='utf-8')
        print(json.dumps(dict(stage='PUSH_ONLY_PERFORMANCE_TESTS_COMPLETE', nodes=saved['nodes'],
                              performance_cases=9, preserved_correctness_and_profiles=6, next_phase='export')), flush=True)
        return 0
    if phase == 'run':
        code, rows = driver.relay('python3 ' + str(REMOTE / 'pushonly1217_controller.py'), timeout=3400, label='push-only')
        assert code in (0, 1, 3), 'CONTROLLER_EXECUTION_UNCERTAIN'
        saved = driver.progress()
        (OUTPUT / 'progress.json').write_text(json.dumps(saved, indent=2), encoding='utf-8')
        if code:
            print(json.dumps(dict(stage='PUSH_ONLY_EP16_INCOMPLETE', exit_code=code,
                                  completed_cases=len(saved['completed']), nodes=saved['nodes'])), flush=True)
            return code
        assert len(saved['completed']) == 15
        print(json.dumps(dict(stage='PUSH_ONLY_EP16_TESTS_COMPLETE', cases=15, nodes=saved['nodes'],
                              next_phase='export')), flush=True)
        return 0
    combined_path = OUTPUT / 'combined-progress.json'
    saved = json.loads(combined_path.read_text(encoding='utf-8')) if phase == 'export' and combined_path.is_file() else driver.progress()
    export(saved, profiles_only=phase == 'export_profiles')
    if phase == 'export_profiles':
        import pushonly_device1217
        pushonly_device1217.main()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print('PUSH_ONLY_DRIVER_ERROR ' + type(error).__name__ + ': ' + str(error)[:300], file=sys.stderr)
        raise SystemExit(1)
