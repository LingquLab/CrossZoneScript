"""Fixed experiment matrix and conservative, deterministic combination selection."""
import math
import statistics

REV = '7f679f38de4cbb7f2774c2691cf7211c8aa26e98'
MAIN = 'd488218ad678a81497a6422849d03894a1886b1c'
SIZES = [32, 64, 128, 256, 512, 1024]
DEFAULT = {'DG_COMBINE_SLICE': '0', 'DG_INTERLEAVE_NZ_MAX_TOKENS': '32', 'DG_L1_LOOKAHEAD': '2'}


def matrix(session):
    if session == 'main_before':
        return [('G0', {}, SIZES)]
    if session == 'main_after':
        return [('G6', {}, [32, 64, 128, 1024])]
    assert session == 'candidate'
    return [('G1', dict(DEFAULT), SIZES),
            ('G2', dict(DEFAULT, DG_INTERLEAVE_NZ_MAX_TOKENS='64'), [64]),
            ('G3', dict(DEFAULT, DG_L1_LOOKAHEAD='3'), [32, 64]),
            ('G4', dict(DEFAULT, DG_COMBINE_SLICE='1'), [32, 64, 128])]


def aggregate(records, group_name, bs):
    assert len(records) == 64 and sorted(r['rank'] for r in records) == list(range(64))
    cases = [next(c for c in r['cases'] if c['group'] == group_name and c['bs'] == bs) for r in records]
    assert all(c['correctness'] and c['bitwise_reference'] and c['max_diff'] == 0 and c['urma_rows_correct'] for c in cases)
    assert all(len(c['samples_us']) == 30 and c['references'] == cases[0]['references'] for c in cases)
    maxima = [max(c['samples_us'][i] for c in cases) for i in range(30)]
    assert all(math.isfinite(v) and v > 0 for v in maxima)
    ordered = sorted(maxima)
    p95 = ordered[27] * .45 + ordered[28] * .55
    return dict(group=group_name, bs=bs, p50_us=statistics.median(maxima), p95_us=p95,
                batch_mean_max_rank_us=max(c['batch_mean_us'] for c in cases),
                correctness=True, bitwise_reference=True, max_diff=0,
                urma_rows_correct=True,
                urma_rows_sum=sum(c['urma_rows'] for c in cases),
                expected_urma_rows_sum=sum(c['expected_urma_rows'] for c in cases))


def choose_combination(rows):
    lookup = {(r['group'], r['bs']): r for r in rows}
    eligible = []
    for group, sizes in [('G2', [64]), ('G3', [32, 64]), ('G4', [32, 64, 128])]:
        # A gain needs at least 1us and 1%; P95 and continuous calls must not regress >0.5%.
        gain = any(lookup[('G1', bs)]['p50_us'] - lookup[(group, bs)]['p50_us'] >=
                   max(1., lookup[('G1', bs)]['p50_us'] * .01)
                   for bs in sizes if bs in [32, 64])
        stable = all(lookup[(group, bs)][metric] <= lookup[('G1', bs)][metric] * 1.005
                     for bs in sizes for metric in ['p50_us', 'p95_us', 'batch_mean_max_rank_us'])
        if group == 'G4':
            stable = stable and all(lookup[(group, 128)][metric] <= lookup[('G1', 128)][metric]
                                    for metric in ['p50_us', 'p95_us', 'batch_mean_max_rank_us'])
        if gain and stable:
            eligible.append(group)
    env = dict(DEFAULT)
    if 'G2' in eligible:
        env['DG_INTERLEAVE_NZ_MAX_TOKENS'] = '64'
    if 'G3' in eligible:
        env['DG_L1_LOOKAHEAD'] = '3'
    if 'G4' in eligible:
        env['DG_COMBINE_SLICE'] = '1'
    return dict(run=bool(eligible), eligible=eligible, env=env,
                rule='>=max(1us,1%) P50 gain; P50/P95/batch regression <=0.5%; G4 BS128 all three metrics nonregressing')
