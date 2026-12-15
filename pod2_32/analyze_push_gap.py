"""读取已有 32p BIN，对比发送尾部并关联首个 reduce 的上游发送记录。"""
import collections
import csv
import json
from pathlib import Path
import statistics

import native_trace
from route_permutation import shuffled_routes

MATRIX = Path('D:/1-code/261209_mega/sentinel32-compare/reports/matrix01-export05')
RANDOM = Path('D:/1-code/261209_mega/profiling/1215_randomshift')
OUTPUT = RANDOM / 'push-gap-analysis'


def stats(values):
    values = list(values)
    if not values:
        return None
    return dict(n=len(values), min=round(min(values), 4), p10=round(native_trace.percentile(values, .10), 4),
        p50=round(statistics.median(values), 4), p90=round(native_trace.percentile(values, .90), 4),
        p95=round(native_trace.percentile(values, .95), 4), max=round(max(values), 4))


def routes_for(bs, routing):
    routes = [[[(route % 32)*12 + (route // 32) % 12
        for route in range(source*bs*6 + token*6, source*bs*6 + token*6 + 6)]
        for token in range(bs)] for source in range(32)]
    if routing == 'random':
        routes, _ = shuffled_routes(routes)
    return routes


def buckets_for(routes):
    buckets = [[[] for _ in range(12)] for _ in range(32)]
    for source, table in enumerate(routes):
        for token, row in enumerate(table):
            for slot, expert in enumerate(row):
                buckets[expert // 12][expert % 12].append((source, token, slot))
    assert all(len(rows) == len(routes[0])//2 for rank in buckets for rows in rank)
    return buckets


def cases():
    result = []
    for folder in sorted((MATRIX/'cases').iterdir()):
        if '-matrix01-profile-' in folder.name:
            result.append(('balanced', MATRIX, folder))
    for name, bs in (('summary.json', 256), ('summary-bs512.json', 512)):
        summary = json.loads((RANDOM/name).read_text(encoding='utf-8'))
        raw = Path(summary['raw'])
        for row in summary['profiling']:
            if '-bs'+str(bs)+'-' in row['case']:
                result.append(('random', raw, raw/'cases'/row['case']))
    assert len(result) == 20, 'EXPECTED_TWENTY_PAIRED_PROFILE_CASES'
    assert len({folder.name for _, _, folder in result}) == 20
    return result


def load_case(routing, raw, folder):
    ranks, config = native_trace.case_info(folder)
    names = json.loads((raw/'meta'/('phase-names-'+config['variant']+'.json')).read_text(encoding='utf-8'))
    all_lanes, origins, alignments, reference = {}, {}, {}, set()
    event_counts = collections.Counter()
    route_hashes = set()
    for rank, (path, records) in ranks.items():
        last = records[-1]
        assert len(records) == 3 and last['profiled'] and last['mismatch'] == last['nan'] == last['tail_mismatch'] == 0
        metadata = json.loads(path.with_name(f'rank{rank:02d}-phase.bin.json').read_text(encoding='utf-8'))
        assert metadata['complete'] and metadata['dropped'] == 0 and metadata['shape'][0] == 96
        assert metadata['clock_alignment'] == last['alignment'] and metadata['cycles_per_us'] == 1000
        alignments[rank] = last['alignment']
        reference.add(last['alignment']['reference_cycle'])
        if routing == 'random':
            route_hashes.add(last['routes_sha256'])
            local = json.loads(path.with_name(f'rank{rank:02d}-routing.json').read_text(encoding='utf-8'))
            _, expected = shuffled_routes(routes_for(config['bs'], 'balanced'))
            assert local == expected['ranks'][rank], 'ROUTING_PROVENANCE_MISMATCH'
        decoded = list(native_trace.lanes(path.with_name(f'rank{rank:02d}-phase.bin'), metadata))
        origins[rank] = min(start for _, start, stop, _ in decoded if stop > start)
        for lane, start, stop, events in decoded:
            event_counts.update(names[str(row[2])] for row in events)
            core, sub = divmod(lane, 3)
            if sub == 0:
                continue
            grouped = collections.defaultdict(list)
            for row in events:
                grouped[names[str(row[2])]].append(row)
            aiv = 2*core + sub - 1
            all_lanes[rank, aiv] = dict(rank=rank, aiv=aiv, start=start, stop=stop, events=grouped)
    assert len(reference) == 1 and len(all_lanes) == 2048
    if routing == 'random':
        _, expected = shuffled_routes(routes_for(config['bs'], 'balanced'))
        assert route_hashes == {expected['routes_sha256']}
    origin = min(origins[rank]+alignments[rank]['offset_cycles'] for rank in ranks)
    return dict(config, routing=routing, raw=str(raw), origins=origins, alignments=alignments,
        global_origin=origin, lanes=all_lanes, event_counts=dict(event_counts))


def analyze(case):
    bs = case['bs']
    buckets = buckets_for(routes_for(bs, case['routing']))
    posts, sender_rows = {}, {}
    rank_rows, lane_rows = [], []
    global_last = []
    for (rank, aiv), lane in sorted(case['lanes'].items()):
        pushes = sorted(lane['events']['CombineIssue'])
        if not pushes:
            continue
        assert aiv % 2 == 1, 'PAYLOAD_ISSUE_ON_EVEN_AIV'
        counters = collections.Counter()
        core = aiv//2
        for row in pushes:
            _, end, _, block, expert, rows, _, _ = row
            assert 0 <= expert < 12 and block == expert and rows == 1, 'UNEXPECTED_PUSH_RECORD_GEOMETRY'
            source_row = core + 32*counters[block]
            counters[block] += 1
            destination = buckets[rank][expert][source_row]
            assert destination not in posts, 'DUPLICATE_ROUTE_ISSUE'
            posts[destination] = dict(cycle=end+case['alignments'][rank]['offset_cycles'], producer=rank,
                error=case['alignments'][rank]['error_bound_cycles'])
        first, last = min(row[0] for row in pushes), max(row[1] for row in pushes)
        source = dict(rank=rank, aiv=aiv, issue_rows=len(pushes),
            first_issue_us=(first-case['origins'][rank])/1000, last_issue_us=(last-case['origins'][rank])/1000,
            issue_span_us=(last-first)/1000, active_issue_us=sum(row[1]-row[0] for row in pushes)/1000,
            last_issue_aligned=last+case['alignments'][rank]['offset_cycles'])
        sender_rows[rank, aiv] = source
        global_last.append(source['last_issue_aligned'])
    assert len(posts) == 32*bs*6 and len(posts) == case['event_counts']['CombineIssue']
    for rank in range(32):
        senders = [row for (r, _), row in sender_rows.items() if r == rank]
        rank_rows.append(dict(rank=rank, last_issue_us=max(row['last_issue_us'] for row in senders),
            first_issue_us=min(row['first_issue_us'] for row in senders)))
    bad_alignment = 0
    adjacent_reduce = {0: [], 1: []}
    for (rank, aiv), lane in sorted(case['lanes'].items()):
        reductions = sorted(lane['events']['ReduceTail'])
        if not reductions:
            assert aiv >= bs, 'MISSING_TOKEN_REDUCE'
            continue
        assert len(reductions) == len(range(aiv, bs, 64))
        assert {row[3] for row in reductions} == set(range(aiv, bs, 64))
        adjacent_reduce[aiv % 2].extend((b[0]-a[0])/1000 for a,b in zip(reductions,reductions[1:]))
        begin, _, _, token, *_ = reductions[0]
        aligned = begin+case['alignments'][rank]['offset_cycles']
        producers = [posts[rank, token, slot] for slot in range(6)]
        required = max(row['cycle'] for row in producers)
        error = case['alignments'][rank]['error_bound_cycles']+max(row['error'] for row in producers)
        if aligned-required < -error-500:
            bad_alignment += 1
        owned_required = [max(posts[rank, t, slot]['cycle'] for slot in range(6)) for t in range(aiv, bs, 64)]
        result = dict(rank=rank, aiv=aiv, first_token=token,
            first_reduce_us=(begin-case['origins'][rank])/1000,
            required_route_issue_us=(required-case['origins'][rank]-case['alignments'][rank]['offset_cycles'])/1000,
            after_required_issue_us=(aligned-required)/1000,
            earliest_owned_issue_to_reduce_us=(aligned-min(owned_required))/1000,
            clock_error_bound_us=error/1000,
            first_reduce_global_us=(aligned-case['global_origin'])/1000)
        sender = sender_rows.get((rank, aiv))
        if sender:
            result.update(sender)
            result.update(own_issue_to_reduce_us=result['first_reduce_us']-sender['last_issue_us'],
                required_issue_after_own_issue_us=max(0, required-sender['last_issue_aligned'])/1000,
                after_both_issue_us=(aligned-max(required, sender['last_issue_aligned']))/1000)
        lane_rows.append(result)
    odd = [row for row in lane_rows if row['aiv'] % 2 and 'last_issue_us' in row]
    even = [row for row in lane_rows if row['aiv'] % 2 == 0]
    summary = dict(case=case['case'], routing=case['routing'], bs=bs, backend=case['backend'], variant=case['variant'],
        rank_sender_tail_us=stats(row['last_issue_us'] for row in rank_rows),
        active_lane_sender_end_us=stats(row['last_issue_us'] for row in sender_rows.values()),
        lane_issue_span_us=stats(row['issue_span_us'] for row in sender_rows.values()),
        lane_active_issue_us=stats(row['active_issue_us'] for row in sender_rows.values()),
        global_last_issue_us=round((max(global_last)-case['global_origin'])/1000, 4),
        odd_issue_to_first_reduce_us=stats(row['own_issue_to_reduce_us'] for row in odd),
        odd_required_issue_after_own_issue_us=stats(row['required_issue_after_own_issue_us'] for row in odd),
        odd_after_both_issue_us=stats(row['after_both_issue_us'] for row in odd),
        even_after_required_issue_us=stats(row['after_required_issue_us'] for row in even),
        first_reduce_even_us=stats(row['first_reduce_us'] for row in even),
        first_reduce_odd_us=stats(row['first_reduce_us'] for row in odd),
        adjacent_reduce_even_us=stats(adjacent_reduce[0]), adjacent_reduce_odd_us=stats(adjacent_reduce[1]),
        first_reduce_before_global_last_issue=sum(row['first_reduce_global_us'] < (max(global_last)-case['global_origin'])/1000 for row in lane_rows),
        calibration_max_error_us=round(max(row['clock_error_bound_us'] for row in lane_rows), 4),
        dependency_timing_outside_error_bound=bad_alignment,
        event_counts=case['event_counts'],
        rank0_samples=[{key:round(value,4) if isinstance(value,float) else value for key,value in row.items() if key!='last_issue_aligned'}
            for row in lane_rows if row['rank']==0 and row['aiv'] in (1,3,5,17,33,49,61,63)])
    return summary, sender_rows, lane_rows, rank_rows


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader(); writer.writerows(rows)


def main():
    OUTPUT.mkdir(exist_ok=True)
    summaries, senders, lane_csv, rank_csv = {}, {}, [], []
    for routing, raw, folder in cases():
        case = load_case(routing, raw, folder)
        key = routing, case['bs'], case['backend'], case['variant']
        assert key not in summaries
        summary, sender, lanes, ranks = analyze(case)
        summaries[key], senders[key] = summary, sender
        identity = {name:summary[name] for name in ('case','routing','bs','backend','variant')}
        lane_csv += [dict(identity, **{key:value for key,value in row.items() if key!='last_issue_aligned'}) for row in lanes]
        rank_csv += [dict(identity, **row) for row in ranks]
    expected = {('balanced',bs,backend) for bs in (32,64,128,256) for backend in ('mte','urma')}
    expected |= {('random',bs,'mte') for bs in (256,512)}
    assert set(key[:3] for key in summaries) == expected and len(summaries) == 20
    pairs = []
    for key in sorted(expected):
        original, sentinel = summaries[key+('original',)], summaries[key+('sentinel',)]
        a, b = senders[key+('original',)], senders[key+('sentinel',)]
        assert set(a) == set(b) and all(a[lane]['issue_rows'] == b[lane]['issue_rows'] for lane in a)
        deltas = [b[lane]['last_issue_us']-a[lane]['last_issue_us'] for lane in a]
        delta = sentinel['rank_sender_tail_us']['p50']-original['rank_sender_tail_us']['p50']
        def compact(row):
            return dict(push_rank_tail_p50_us=row['rank_sender_tail_us']['p50'],
                push_rank_tail_p95_us=row['rank_sender_tail_us']['p95'],
                push_global_end_us=row['global_last_issue_us'],
                issue_span_p50_us=row['lane_issue_span_us']['p50'],
                odd_gap_p50_us=row['odd_issue_to_first_reduce_us']['p50'],
                odd_gap_p95_us=row['odd_issue_to_first_reduce_us']['p95'],
                odd_upstream_issue_after_own_p50_us=row['odd_required_issue_after_own_issue_us']['p50'],
                odd_after_both_issue_p50_us=row['odd_after_both_issue_us']['p50'],
                odd_after_both_issue_p95_us=row['odd_after_both_issue_us']['p95'],
                even_after_required_issue_p50_us=row['even_after_required_issue_us']['p50'],
                adjacent_reduce_odd_p50_us=row['adjacent_reduce_odd_us']['p50'] if row['adjacent_reduce_odd_us'] else None,
                adjacent_reduce_even_p50_us=row['adjacent_reduce_even_us']['p50'] if row['adjacent_reduce_even_us'] else None,
                reductions_before_global_last_issue=row['first_reduce_before_global_last_issue'],
                timing_outside_error_bound=row['dependency_timing_outside_error_bound'],
                calibration_error_bound_us=row['calibration_max_error_us'])
        pair = dict(routing=key[0], bs=key[1], backend=key[2], captures_per_variant=1, ranks=32,
            active_sender_lanes=len(a), original=compact(original), sentinel=compact(sentinel),
            sender_tail_delta_us=round(delta,4), sender_tail_delta_percent=round(100*delta/original['rank_sender_tail_us']['p50'],4),
            paired_lane_end_delta_us=stats(deltas))
        pairs.append(pair)
        print(json.dumps(dict(stage='PUSH_GAP_PAIR', **pair),separators=(',',':')),flush=True)
    result = dict(pairs=pairs, cases=list(summaries.values()),
        measurement=dict(unit='us', rank_end_origin='minimum active lane start of that rank',
            global_end_origin='minimum clock-aligned lane start across 32 ranks',
            capture_count_per_variant=1, issue_end='last CombineIssue end; instruction issue boundary, not remote DMA arrival',
            gap='first ReduceTail begin minus last CombineIssue end in the same odd AIV',
            route_mapping='reconstructed exact source/token/slot buckets and per-core 32-row stride; all routes covered once',
            residual='after both own last issue and all six upstream route issue ends; contains unmeasured arrival/drain/detection/preload',
            statistical_significance='not established by one profiled launch; ranks/lanes are not independent repeated launches'))
    (OUTPUT/'summary.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    write_csv(OUTPUT/'per-aiv.csv',lane_csv)
    write_csv(OUTPUT/'per-rank-push-end.csv',rank_csv)
    print(json.dumps(dict(stage='PUSH_GAP_ANALYSIS_COMPLETE',root=str(OUTPUT),matched_pairs=len(pairs),profiled_cases=len(summaries),
        rank_captures=len(summaries)*32,trace_dropped=0,new_npu_tests=0,bs1024='PAUSED',
        significant_test='not possible from one capture per variant')),flush=True)
    for key, summary in summaries.items():
        if key[3]=='sentinel' and key[2]=='mte' and (key[1]==256 or key[1]==512):
            print(json.dumps(dict(stage='SENTINEL_GAP_SAMPLES',routing=key[0],bs=key[1],samples=summary['rank0_samples']),separators=(',',':')),flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
