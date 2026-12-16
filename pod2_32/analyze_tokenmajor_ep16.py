"""Analyze saved Step 1 traces only; never launch NPU work or change kernels."""
import collections
import json
from pathlib import Path
import sys

import analyze_cachefix_ep16 as reader
import analyze_castfuse_ep16 as detail

ROOT = Path('D:/1-code/261209_mega/profiling/1216_tokenmajor_ep16')
PINS = dict(baseline='d6e8024294c9ea7f702bd06a7931bb9e490e447d',
            tokenmajor='0d169414b9e080b3e9e487da66ee4caf33557dc7')
LAYOUTS = dict(baseline='slot-major', tokenmajor='token-major')


def push_and_arrival(case):
    world, tokens, topk, hidden = case['ranks'], case['bs'], 6, 5120
    experts = 384 // world
    buckets = [[[] for _ in range(experts)] for _ in range(world)]
    for receiver in range(world):
        for token in range(tokens):
            for slot in range(topk):
                route = receiver * tokens * topk + token * topk + slot
                buckets[route % world][route // world % experts].append((receiver, token, slot))
    posts, retired, spans, row_deltas = {}, {}, [], []
    retire_by_rank = collections.defaultdict(list)
    for (rank, aiv), lane in sorted(case['lanes'].items()):
        issues = sorted(lane['events']['CombineIssue'])
        if not issues:
            continue
        assert aiv % 2 == 1 and len(issues) == 48
        counts = collections.Counter()
        peer_rows = collections.defaultdict(list)
        for _, end, _, block, expert, count, *_ in issues:
            assert block == expert and count == 1
            source_row = aiv // 2 + 32 * counts[expert]
            counts[expert] += 1
            key = buckets[rank][expert][source_row]
            assert key not in posts
            posts[key] = end + case['alignment'][rank]['offset_cycles']
            receiver, token, slot = key
            physical_row = token * topk + slot if case['variant'] == 'tokenmajor' else slot * tokens + token
            peer_rows[receiver].append(physical_row)
        for rows in peer_rows.values():
            row_deltas.extend(b - a for a, b in zip(rows, rows[1:]))
        drains = sorted(lane['events']['CommDrain'])
        assert len(drains) == 2 and drains[0][0] >= issues[-1][1]
        first, last, retire = issues[0][0], issues[-1][1], drains[0][1]
        origin = case['origins'][rank]
        retired[rank, aiv] = dict(retire_end_us=(retire-origin)/1000,
            first_issue_to_retire_us=(retire-first)/1000,
            last_issue_to_retire_us=(retire-last)/1000,
            last_issue_to_drain_begin_us=(drains[0][0]-last)/1000)
        retire_by_rank[rank].append(retire)
        spans.append(retired[rank, aiv])
    assert len(posts) == world * tokens * topk and len(retired) == world * 32
    role = {key: collections.defaultdict(list) for key in ('even', 'odd')}
    loads, probes = collections.defaultdict(list), collections.defaultdict(list)
    for (rank, aiv), lane in sorted(case['lanes'].items()):
        values = role['odd' if aiv % 2 else 'even']
        events = lane['events']
        reductions = sorted(events['ReduceTail'])
        for begin, end, _, token, *_ in reductions:
            visits = [row for row in events['SentinelProbe'] if row[3] == token]
            assert visits
            ready_end = max(row[1] for row in visits)
            required = max(posts[rank, token, slot] for slot in range(topk))
            values['latest_required_issue_to_ready_probe_end_us'].append(
                (ready_end + case['alignment'][rank]['offset_cycles'] - required)/1000)
            values['latest_required_issue_to_reduce_begin_us'].append(
                (begin + case['alignment'][rank]['offset_cycles'] - required)/1000)
            nested = events['ReduceRouteLoad'] + events['ReduceRouteAccumulate']
            nested_time = sum(row[1]-row[0] for row in nested if row[3] == token)
            values['reduce_other_issue_wait_us'].append((end-begin-nested_time)/1000)
        gap_probe = 0
        gaps = sum(b[0]-a[1] for a, b in zip(reductions, reductions[1:]))
        for left, right in zip(reductions, reductions[1:]):
            gap_probe += sum(row[1]-row[0] for row in events['SentinelProbe']
                             if left[1] <= row[0] <= row[1] <= right[0])
        values['inter_token_probe_sum_us'].append(gap_probe/1000)
        values['inter_token_other_issue_wait_sum_us'].append((gaps-gap_probe)/1000)
        for row in events['ReduceRouteLoad']:
            loads[str(row[4])].append((row[1]-row[0])/1000)
        for begin, end, _, _, pending, ready, *_ in events['SentinelProbe']:
            key = f"pending{pending.bit_count()}_new{(pending & ready).bit_count()}"
            probes[key].append((end-begin)/1000)
    summary = dict(
        sender_retirement={key: reader.stats(row[key] for row in spans) for key in spans[0]},
        rank_sender_retirement_end_us=reader.stats(
            (max(values)-case['origins'][rank])/1000 for rank, values in retire_by_rank.items()),
        global_sender_retirement_end_us=round((max(max(values)+case['alignment'][rank]['offset_cycles']
            for rank, values in retire_by_rank.items())-case['origin'])/1000,4),
        even={key:reader.stats(values) for key,values in role['even'].items()},
        odd={key:reader.stats(values) for key,values in role['odd'].items()},
        per_route_load_issue_wait_us={key:reader.stats(values) for key,values in sorted(loads.items())},
        probe_visit_by_pending_and_new_routes_us={key:reader.stats(values) for key,values in sorted(probes.items())},
        sender_same_receiver_row_delta_counts=dict(collections.Counter(row_deltas)),
        sender_same_receiver_abs_row_delta=reader.stats(abs(value) for value in row_deltas),
        routed_transfer_rows=len(posts), routed_transfer_bytes=len(posts)*hidden*2)
    return summary, retired


def main():
    saved = json.loads((ROOT/'summary.json').read_text(encoding='utf-8'))
    assert saved['revisions'] == PINS and saved['ep'] == 16 and saved['bs'] == 256
    assert saved['nodes'] == [66,67] and saved['backend'] == 'mte' and saved['routing'] == 'balanced'
    assert len(saved['performance']) == len(saved['profiling']) == 2
    raw = Path(saved['raw'])
    plan = json.loads((raw/'meta/benchmark-plan.json').read_text())
    assert plan['revisions'] == PINS and plan['receive_layouts'] == LAYOUTS
    assert plan['generated']['bench.py'] == '2a70477bd114ca0c770695893f7513f5001eb0e7cf100d8aa23344fb7d889bcb'
    cases, senders, retired, all_rows = [], {}, {}, []
    for variant, pin in PINS.items():
        folders = [path for path in (raw/'cases').iterdir()
                   if f'-tokenmajor-{variant}-' in path.name and '-profile-' in path.name]
        assert len(folders) == 1
        case = reader.capture(folders[0], raw, pin, 16, 'tokenmajor16', source_variant=variant)
        summary, senders[variant], rows = reader.analyze(case)
        summary['detail'] = detail.extra_statistics(case)
        summary['flow'], retired[variant] = push_and_arrival(case)
        cases.append(summary)
        all_rows.extend(rows)
    left, right = senders['baseline'], senders['tokenmajor']
    assert set(left) == set(right)
    paired_push = {key:reader.stats(right[index][key]-left[index][key] for index in left)
        for key in ('end_us','span_us','active_us')}
    paired_retirement = {key:reader.stats(retired['tokenmajor'][index][key]-retired['baseline'][index][key]
        for index in retired['baseline']) for key in ('retire_end_us','first_issue_to_retire_us','last_issue_to_retire_us')}
    detail.PINS = PINS
    result = dict(revisions=PINS, nodes=saved['nodes'], cases=cases,
        paired_sender_deltas_us=paired_push, paired_sender_retirement_deltas_us=paired_retirement,
        performance=saved['performance'], clocks=detail.clock_evidence(saved),
        address_geometry=dict(row_bytes=10240,
            consecutive_routes_within_token_bytes=dict(baseline=256*10240,tokenmajor=10240),
            adjacent_aivs_same_route_bytes=dict(baseline=10240,tokenmajor=6*10240),
            same_aiv_next_owned_token_bytes=dict(baseline=64*10240,tokenmajor=64*6*10240)),
        semantics=dict(new_npu_tests=0,captures_per_variant=1,
            intervals='Software issue/wait intervals; do not sum overlapping lanes or unrelated medians as wall time',
            push='CombineIssue end is submission, not remote payload arrival',
            retirement='First CommDrain end retires prior local MTE3 work; not a per-packet remote arrival timestamp',
            probe='MTE2 to Vector and Vector to Scalar dependencies; may include prior token vector work',
            arithmetic='Fused Cast+Add and UB layout unchanged; route event width is not pure arithmetic time',
            arrival='Latest required sender issue to ready probe is a calibrated observation interval, not pure network latency'))
    output = ROOT/'analysis'
    output.mkdir(exist_ok=True)
    (output/'summary.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    reader.write_csv(output/'per-aiv.csv',all_rows)
    result['cases'] = [detail.compact(case) for case in cases]
    encoded = json.dumps(dict(stage='TOKENMAJOR_PROFILE_ANALYSIS_COMPLETE', root=str(output), **result),
                         separators=(',',':'),allow_nan=False)
    assert len(encoded.encode()) < 55000
    print(encoded,flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        frames=[]
        frame=error.__traceback__
        while frame is not None:
            frames.append(dict(file=Path(frame.tb_frame.f_code.co_filename).name,
                function=frame.tb_frame.f_code.co_name,line=frame.tb_lineno))
            frame=frame.tb_next
        print('TOKENMAJOR_ANALYSIS_ERROR '+json.dumps(dict(error=type(error).__name__,
            detail=str(error)[:350],frames=frames[-4:])),file=sys.stderr)
        raise SystemExit(1)
