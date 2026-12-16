"""只读分析三版已完成的 EP16 trace，统计探测、规约和 AIV 完成时间。"""
import collections
import json
from pathlib import Path
import sys

import analyze_cachefix_ep16 as reader
import native_trace

ROOT = Path('D:/1-code/261209_mega/profiling/1216_castfuse_ep16')
PINS = dict(original='2e382568da63fe28f45f4397949465a0d20980e1',
            sentinel='5eea22992428c920b7a62dde1afab853c5a47486',
            fused='d6e8024294c9ea7f702bd06a7931bb9e490e447d')


def extra_statistics(case):
    roles = {parity: collections.defaultdict(list) for parity in ('even', 'odd')}
    rank_ends = collections.defaultdict(lambda: {'even': [], 'odd': []})
    by_route = collections.defaultdict(list)
    for (rank, aiv), lane in sorted(case['lanes'].items()):
        parity = 'odd' if aiv % 2 else 'even'
        values = roles[parity]
        events = lane['events']
        reductions = sorted(events['ReduceTail'])
        assert len(reductions) == 4
        rank_ends[rank][parity].append(max(row[1] for row in reductions))
        probes = events['SentinelProbe']
        zero_progress = slot_reads = discovered = 0
        for begin, end, _, token, pending, ready, *_ in probes:
            assert 0 < pending < 64 and 0 <= ready < 64
            new_ready = pending & ready
            zero_progress += int(new_ready == 0)
            slot_reads += pending.bit_count()
            discovered += new_ready.bit_count()
            values['probe_visit_us'].append((end-begin)/1000)
        if probes:
            assert discovered == 24
            values['probe_no_new_route_fraction'].append(zero_progress/len(probes))
            values['probe_pending_slot_samples'].append(slot_reads)
        values['inter_token_gap_sum_us'].append(sum((b[0]-a[1])/1000
            for a, b in zip(reductions, reductions[1:])))
        for reduction in reductions:
            begin, end, _, token, *_ = reduction
            values['one_token_reduce_us'].append((end-begin)/1000)
            token_probes = [row for row in probes if row[3] == token]
            if token_probes:
                values['ready_probe_to_reduce_us'].append((begin-max(row[1] for row in token_probes))/1000)
            loads = [row for row in events['ReduceRouteLoad'] if row[3] == token]
            accumulates = [row for row in events['ReduceRouteAccumulate'] if row[3] == token]
            if case['variant'] != 'original':
                assert len(loads) == len(accumulates) == 7
                assert {row[4] for row in loads} == {row[4] for row in accumulates} == set(range(7))
                assert all(begin <= row[0] <= row[1] <= end for row in loads+accumulates)
                values['begin_to_first_accumulate_issue_us'].append((min(row[0] for row in accumulates)-begin)/1000)
                values['last_accumulate_to_reduce_end_us'].append((end-max(row[1] for row in accumulates))/1000)
                for row in accumulates:
                    by_route[row[4]].append((row[1]-row[0])/1000)
    tails = []
    for rank, ends in sorted(rank_ends.items()):
        even, odd = max(ends['even']), max(ends['odd'])
        origin = case['origins'][rank]
        tails.append(dict(rank=rank, even_last_reduce_us=(even-origin)/1000,
            odd_last_reduce_us=(odd-origin)/1000, odd_minus_even_us=(odd-even)/1000))
    return dict(
        even={key: reader.stats(values) for key, values in roles['even'].items()},
        odd={key: reader.stats(values) for key, values in roles['odd'].items()},
        per_route_accumulate_issue_us={str(route): reader.stats(values) for route, values in sorted(by_route.items())},
        rank_latest_reduce=dict(
            even=reader.stats(row['even_last_reduce_us'] for row in tails),
            odd=reader.stats(row['odd_last_reduce_us'] for row in tails),
            odd_minus_even=reader.stats(row['odd_minus_even_us'] for row in tails),
            odd_later_ranks=sum(row['odd_minus_even_us'] > 0 for row in tails),
            ranks=len(tails)))


def clock_evidence(saved):
    raw = Path(saved['raw'])
    result = []
    for variant in PINS:
        runs = [row for row in saved['per_run'] if row['variant'] == variant]
        assert len(runs) == 3
        errors = []
        warmups = measured = 0
        for run in runs:
            ranks, config = native_trace.case_info(raw/'cases'/run['case'], world_size=16)
            assert (config['variant'] == 'original') == (variant == 'original')
            for _, rows in ranks.values():
                assert len(rows) == 40 and sum(row['measured'] for row in rows) == 30
                for row in rows:
                    assert not row['profiled']
                    errors.append(row['alignment']['error_bound_cycles']/1000)
                    measured += int(row['measured'])
                    warmups += int(not row['measured'])
        result.append(dict(variant=variant, rank_launch_records=len(errors),
            measured_rank_launches=measured, warmup_rank_launches=warmups,
            calibration_error_us=reader.stats(errors)))
    return result


def compact(summary):
    summary.pop('rank0_samples', None)
    for parity in ('even', 'odd'):
        summary[parity] = {key: None if value is None else
            {name: value[name] for name in ('p50', 'p95')} for key, value in summary[parity].items()}
    return summary


def main():
    saved = json.loads((ROOT/'summary.json').read_text(encoding='utf-8'))
    assert saved['revisions'] == PINS and saved['ep'] == 16 and saved['bs'] == 256
    assert saved['backend'] == 'mte' and saved['routing'] == 'balanced'
    assert len(saved['performance']) == len(saved['profiling']) == 3
    assert all(row['runs'] == 3 and row['samples'] == 90 for row in saved['performance'])
    raw = Path(saved['raw'])
    plan = json.loads((raw/'meta/benchmark-plan.json').read_text())
    assert plan['revisions'] == PINS and plan['world_size'] == 16
    assert plan['generated']['bench.py'] == 'f87bcd4e9d064c07afcba28e09dde60a811ee3ee5ef11e08334ff4cbaefa9b2d'
    cases, all_rows = [], []
    for variant, pin in PINS.items():
        folders = [path for path in (raw/'cases').iterdir()
                   if f'-castfuse-{variant}-' in path.name and '-profile-' in path.name]
        assert len(folders) == 1
        case = reader.capture(folders[0], raw, pin, 16, 'castfuse16', source_variant=variant)
        summary, _, rows = reader.analyze(case)
        summary['detail'] = extra_statistics(case)
        cases.append(summary)
        all_rows.extend(rows)
    result = dict(revisions=PINS, nodes=saved['nodes'], cases=cases,
        performance=saved['performance'], clocks=clock_evidence(saved),
        semantics=dict(new_npu_tests=0, captures_per_variant=1,
            intervals='Software issue/wait intervals; overlapping AIV durations must not be added as wall time',
            probe='No-new-route means pending & ready == 0; arrival waiting and processing are both included',
            reduce='Original ReduceTail starts after input wait; Sentinel ReduceTail includes input/output/restore issue',
            latest_reduce='Per-rank maximum ReduceTail end; not a measured hardware critical path',
            push='Last CombineIssue end is submission, not remote arrival'))
    output = ROOT/'analysis'
    output.mkdir(exist_ok=True)
    (output/'summary.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    reader.write_csv(output/'per-aiv.csv', all_rows)
    result['cases'] = [compact(case) for case in cases]
    encoded = json.dumps(dict(stage='CASTFUSE_PROFILE_ANALYSIS_COMPLETE', root=str(output), **result),
                         separators=(',', ':'), allow_nan=False)
    assert len(encoded.encode('utf-8')) < 55000
    print(encoded, flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        frames = []
        frame = error.__traceback__
        while frame is not None:
            frames.append(dict(file=Path(frame.tb_frame.f_code.co_filename).name,
                               function=frame.tb_frame.f_code.co_name, line=frame.tb_lineno))
            frame = frame.tb_next
        print('CASTFUSE_ANALYSIS_ERROR ' + json.dumps(dict(error=type(error).__name__,
            detail=str(error)[:350], frames=frames[-4:])), file=sys.stderr)
        raise SystemExit(1)
