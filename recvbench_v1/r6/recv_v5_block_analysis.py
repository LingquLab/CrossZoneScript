"""Validate complete receive-block envelopes without substituting summed issue times."""
import math
from collections import Counter, defaultdict


def collect_trace(data, rank, sample):
    metadata = data['metadata']
    assert metadata['timer_protocol'] == 5 and metadata['cycles_per_us'] == 1000
    blocks, issues = {}, defaultdict(list)
    for event in data['traceEvents']:
        name = event.get('name', '')
        if not name.startswith(('AIV_DISPATCH_BLOCK_', 'AIV_DISPATCH_ISSUE_')):
            continue
        assert event.get('ph') == 'X' and event['pid'] == rank
        tid = int(event['tid'])
        core, lane = divmod(tid, 3)
        assert 0 <= core < 32 and lane == 2, ('receive event outside AIV1', rank, core, lane)
        start, duration = float(event['ts']), float(event['dur'])
        assert math.isfinite(start) and math.isfinite(duration) and duration >= 0
        tile, rows = int(event['args']['routed_tile']), int(event['args']['dispatch_rows'])
        assert tile >= 0 and 0 < rows <= 256
        key = core, tile
        if name.startswith('AIV_DISPATCH_BLOCK_'):
            assert key not in blocks and duration > 0
            blocks[key] = dict(rank=rank, sample=sample, core=core, tile=tile, rows=rows,
                start_us=start, duration_us=duration, self_source_core=(core == rank // 2))
        else:
            issues[key].append(dict(start=start, end=start + duration, rows=rows))
    counts = Counter(core for core, _ in blocks)
    assert set(counts) == set(range(32)) and all(counts[c] == 6 for c in counts), (
        'expected six complete balanced256 blocks on every AIV1 core', rank, sample, dict(counts))
    assert set(issues) == set(blocks), ('issue/block tags differ', rank, sample)
    for key, block in blocks.items():
        assert block['rows'] == 8, ('unexpected per-core balanced256 rows', block)
        submitted = issues[key]
        assert sum(row['rows'] for row in submitted) == block['rows'], ('missing receive rows', rank, key)
        assert all(row['start'] >= block['start_us'] - .001 and
            row['end'] <= block['start_us'] + block['duration_us'] + .001 for row in submitted), (
                'issue not contained by complete block', rank, sample, key)
        block['issue_event_count'] = len(submitted)
        block['issue_row_histogram'] = dict(Counter(row['rows'] for row in submitted))
    return list(blocks.values())


def summarize_blocks(records, describe):
    ranks = defaultdict(list)
    for record in records:
        ranks[record['rank']].append(record)
    assert set(ranks) == set(range(64)), 'Missing rank receive-block evidence'
    per_rank = []
    for rank, values in sorted(ranks.items()):
        assert len(values) == 3 * 32 * 6
        assert set(row['sample'] for row in values) == {0, 1, 2}
        cores = defaultdict(list)
        for row in values:
            cores[row['core']].append(row)
        assert set(cores) == set(range(32))
        core_statistics = []
        for core, rows in sorted(cores.items()):
            assert len(rows) == 18
            core_statistics.append(dict(core=core, self_source_core=(core == rank // 2),
                duration_us=describe(row['duration_us'] for row in rows), samples=rows))
        per_rank.append(dict(rank=rank, duration_us=describe(row['duration_us'] for row in values),
            per_core=core_statistics,
            per_trace=[dict(sample=sample, duration_us=describe(row['duration_us'] for row in values
                if row['sample'] == sample)) for sample in range(3)]))
    rank0 = per_rank[0]
    worst_core_median = max(row['duration_us']['median'] for row in rank0['per_core'])
    issue_rows = Counter()
    for row in records:
        issue_rows.update(row['issue_row_histogram'])
    return dict(measurement='native v5 AIV_DISPATCH_BLOCK complete envelope',
        boundary='successful cursor query through initialization, flags/retries, copies/reorder, progress publication and MTE3 drain',
        samples_per_rank=576, samples_per_core=18, cores_per_rank=32, self_source_cores_included=True,
        pooled_duration_us=describe(row['duration_us'] for row in records), per_rank=per_rank,
        issue_row_histogram=dict(issue_rows),
        rank0_statistics=dict(pooled_p50_us=rank0['duration_us']['median'],
            pooled_p95_us=rank0['duration_us']['p95'], maximum_us=rank0['duration_us']['max'],
            worst_core_p50_us=worst_core_median),
        interpretation='Complete timer envelopes; issue events count submitted rows only and are never summed into block or kernel latency')
