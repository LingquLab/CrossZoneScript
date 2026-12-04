"""严格检查 rank/轮次完整性，按每轮最慢 rank 汇总时钟微基准。"""
import math
import statistics


def describe(values):
    assert values and all(isinstance(x, (int, float)) and math.isfinite(x) and x >= 0 for x in values)
    return dict(median=statistics.median(values), min=min(values), max=max(values))


def aggregate(nodes, iterations=20):
    assert len(nodes) == 8
    ranks = [rank for node in nodes for rank in node['ranks']]
    assert len(ranks) == 64 and {r['rank'] for r in ranks} == set(range(64)), 'incomplete_or_duplicate_ranks'
    assert all(r['status'] == 'passed' and r['cleanup_completed'] is True for r in ranks), 'rank_failed_or_cleanup_incomplete'
    by_rank = []
    for rank in ranks:
        measured = [r for r in rank['samples'] if r['phase'] == 'measured']
        keyed = {(r['mode'], r['iteration']): r for r in measured}
        assert len(measured) == len(keyed) == 3 * iterations, 'duplicate_or_missing_samples'
        expected = {(mode, i) for mode in ('zero_deadline', 'calibration', 'complete_api') for i in range(iterations)}
        assert set(keyed) == expected, 'unexpected_sample_keys'
        by_rank.append(keyed)
    metrics, rounds = {}, {}
    for mode, field in [('zero_deadline', 'device_event_us'), ('calibration', 'device_event_us'),
                        ('complete_api', 'host_complete_us')]:
        values = [max(row[(mode, i)][field] for row in by_rank) for i in range(iterations)]
        rounds[mode] = values
        metrics[mode + '_us'] = describe(values)
    skew, bounds = [], []
    for i in range(iterations):
        infos = [row[('complete_api', i)]['alignment'] for row in by_rank]
        assert len({info['release_skew_cycles'] for info in infos}) == 1, 'inconsistent_global_release_skew'
        skew.append(infos[0]['release_skew_cycles'] / 1000)
        bounds.append(max(info['error_bound_cycles'] for info in infos) / 1000)
    metrics['release_skew_us'] = describe(skew)
    metrics['max_rank_error_bound_us'] = describe(bounds)
    return dict(ranks_passed=64, cleanup_completed=64, measured_samples=64 * 3 * iterations,
                aggregation='max_across_64_ranks_per_iteration_then_median_min_max', metrics=metrics,
                per_iteration_max_us=rounds, release_skew_us=skew,
                cold_setup_max_host_us=max(rank['cold_setup_host_us'] for rank in ranks))
