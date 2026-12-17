"""Analyze saved push intervals only; no kernel launch or output-file mutation."""
import collections
import json
from pathlib import Path
import sys

import analyze_cachefix_ep16 as reader


ROOT = Path('D:/1-code/261209_mega/profiling')
BATCHES = (
    ('castfuse', '1216_castfuse_ep16',
     {'original': '2e382568da63fe28f45f4397949465a0d20980e1',
      'fused': 'd6e8024294c9ea7f702bd06a7931bb9e490e447d'}),
    ('tokenmajor', '1216_tokenmajor_ep16',
     {'baseline': 'd6e8024294c9ea7f702bd06a7931bb9e490e447d',
      'tokenmajor': '0d169414b9e080b3e9e487da66ee4caf33557dc7'}),
)


def analyze(root, variants, experiment):
    saved = json.loads((root / 'summary.json').read_text(encoding='utf-8-sig'))
    assert saved['nodes'] == [66, 67] and saved['ep'] == 16 and saved['bs'] == 256
    assert saved['backend'] == 'mte' and saved['routing'] == 'balanced'
    raw = Path(saved['raw'])
    results, lanes = {}, {}
    for variant, pin in variants.items():
        assert saved['revisions'][variant] == pin
        folders = [path for path in (raw / 'cases').iterdir()
                   if f'-{experiment}-{variant}-' in path.name and '-profile-' in path.name]
        assert len(folders) == 1, 'PROFILE_CASE_COUNT'
        case = reader.capture(folders[0], raw, pin, 16, root.name, source_variant=variant)
        by_lane, rank_rows, ordinal = {}, [], collections.defaultdict(list)
        probes = collections.Counter()
        for (rank, aiv), lane in sorted(case['lanes'].items()):
            for event in lane['events']['SentinelProbe']:
                probes['visits'] += 1
                probes['pending_route_reads'] += event[4].bit_count()
                probes['visits_without_new_route'] += int((event[4] & event[5]) == 0)
            events = sorted(lane['events']['CombineIssue'])
            if not events:
                continue
            assert aiv % 2 == 1 and len(events) == 48
            assert all(event[5] == 1 for event in events), 'PUSH_ROW_COUNT'
            durations = [(event[1] - event[0]) / 1000 for event in events]
            span = (events[-1][1] - events[0][0]) / 1000
            active = sum(durations)
            outside = sum((right[0] - left[1]) / 1000 for left, right in zip(events, events[1:]))
            assert abs(span - active - outside) < 0.00001 and outside >= 0
            by_lane[rank, aiv] = dict(span_us=span, active_us=active, outside_us=outside,
                end_us=(events[-1][1] + case['alignment'][rank]['offset_cycles'] - case['origin']) / 1000,
                durations=durations)
            for index, duration in enumerate(durations):
                ordinal[str(index // 8 * 8) + '-' + str(index // 8 * 8 + 7)].append(duration)
        assert len(by_lane) == 512
        for rank in range(16):
            items = [value for (r, _), value in by_lane.items() if r == rank]
            assert len(items) == 32
            rank_rows.append(dict(rank=rank, node=saved['nodes'][rank // 8],
                last_push_end_us=round(max(row['end_us'] for row in items), 4),
                span_us=reader.stats(row['span_us'] for row in items),
                active_us=reader.stats(row['active_us'] for row in items),
                outside_us=reader.stats(row['outside_us'] for row in items)))
        lanes[variant] = by_lane
        results[variant] = dict(revision=pin, ranks=16, sender_lanes=512, rows=512 * 48,
            routed_bytes=512 * 48 * 10240, ranks_detail=rank_rows,
            issue_duration_us_by_ordinal=ordinal and {key: reader.stats(value) for key, value in ordinal.items()},
            probes=dict(probes, packet_tail_samples=20 * probes['pending_route_reads']))
    left, right = (lanes[key] for key in variants)
    paired = {key: reader.stats(right[index][key] - left[index][key] for index in left)
              for key in ('span_us', 'active_us', 'outside_us')}
    ordinal_delta = {}
    for begin in range(0, 48, 8):
        ordinal_delta[str(begin) + '-' + str(begin + 7)] = reader.stats(
            right[index]['durations'][order] - left[index]['durations'][order]
            for index in left for order in range(begin, begin + 8))
    rank_delta = []
    keys = list(variants)
    for a, b in zip(results[keys[0]]['ranks_detail'], results[keys[1]]['ranks_detail']):
        rank_delta.append(dict(rank=a['rank'], node=a['node'],
            last_push_end_us=round(b['last_push_end_us'] - a['last_push_end_us'], 4),
            paired_active_us=reader.stats(right[index]['active_us'] - left[index]['active_us']
                                        for index in left if index[0] == a['rank'])))
    return dict(variants=results, paired_sender_deltas_us=paired,
                paired_issue_duration_deltas_us_by_ordinal=ordinal_delta,
                per_rank_deltas=rank_delta)


def main():
    result = dict(stage='PUSH_BEHAVIOR_SAVED_TRACE_ANALYSIS', new_npu_tests=0,
                  captures_per_variant=1, batches={name: analyze(ROOT / folder, variants, name)
                  for name, folder, variants in BATCHES})
    encoded = json.dumps(result, separators=(',', ':'), allow_nan=False)
    assert len(encoded.encode('utf-8')) < 55000, 'OUTPUT_SIZE_LIMIT'
    print(encoded, flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        frames = []
        frame = error.__traceback__
        while frame is not None:
            frames.append(dict(file=Path(frame.tb_frame.f_code.co_filename).name,
                               function=frame.tb_frame.f_code.co_name, line=frame.tb_lineno))
            frame = frame.tb_next
        print('PUSH_ANALYSIS_ERROR ' + json.dumps(dict(error=type(error).__name__, frames=frames[-4:])),
              file=sys.stderr, flush=True)
        raise SystemExit(1)
