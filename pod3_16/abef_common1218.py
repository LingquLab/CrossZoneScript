"""ABEF 同进程 push-only 实验的寻址、bank 均衡调度和配对统计。"""
import math
import statistics

PIN = PRODUCT_HEAD = '433b607cfbc9563b37839cf27f98e1d993003941'
KERNEL_SHA = 'f02ed3d4ea0609c29f09d462cf97567a9fc4aefb7f0d645e49d01e3083c4d203'
PATTERN = 'ABEFFEBA'
MODES = 'ABEF'
PAIRS = {'E-B': ('E', 'B'), 'F-E': ('F', 'E'), 'F-B': ('F', 'B')}
FORMULAS = {
    'A': 'slot * 256 + token',
    'B': '2 * (token * 6 + slot)',
    'E': '2 * (token * 6 + (slot + token) % 6)',
    'F': '2 * (token * 6 + (slot + token % 64) % 6)',
}


def target_rows(token, slot, mode, tokens=256, topk=6):
    if mode == 'A':
        return slot * tokens + token
    if mode == 'B':
        return 2 * (token * topk + slot)
    if mode == 'E':
        return 2 * (token * topk + (slot + token) % topk)
    if mode == 'F':
        return 2 * (token * topk + (slot + token % 64) % topk)
    raise ValueError('ABEF only supports modes A, B, E and F')


def schedule(phase):
    assert phase == 'perf', 'ABEF_IS_PERFORMANCE_ONLY'
    return [dict(round=index, block=index // 8, position=index % 8,
                 mode=PATTERN[index % 8], bank=index % 2, measured=index >= 80)
            for index in range(320)]


def distribution(values):
    ordered = sorted(values)
    assert ordered and all(math.isfinite(value) for value in ordered)

    def percentile(q):
        position = (len(ordered) - 1) * q
        lower, upper = math.floor(position), math.ceil(position)
        return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)

    return dict(n=len(ordered), p50=percentile(.5), p95=percentile(.95),
                mean=statistics.mean(ordered), min=ordered[0], max=ordered[-1])


def validate_records(records, identity, phase):
    expected = schedule(phase)
    assert len(records) == len(expected)
    assert identity['native_revision'] == PIN and identity['product_head'] == PRODUCT_HEAD
    assert identity['pointers_before'] == identity['pointers_after'], 'WORKSPACE_CHANGED'
    assert identity['payload_sha256_before'] == identity['payload_sha256_after'], 'SOURCE_PAYLOAD_CHANGED'
    assert identity['binary_before'] == identity['binary_after'], 'JIT_BINARY_CHANGED'
    assert identity['metadata_rank_bits_equal'] and identity['metadata_valid_rows'] == 1536
    assert set(identity['metadata_sha256']) == set(MODES)
    assert len(set(identity['metadata_sha256'].values())) == 4
    assert identity['native_hint_token_major'] and identity['kernel_hashes_verified']
    assert identity['combine_route_stride'] == 2 and identity['combine_routed_rows'] == 3072
    binary = identity['binary_before']
    assert binary['sha256'] == KERNEL_SHA and binary['bytes'] > 0, 'ABEF_NATIVE_BINARY_CHANGED'
    checked = set()
    for row, spec in zip(records, expected):
        assert all(row[key] == value for key, value in spec.items()), 'ABEF_SCHEDULE_MISMATCH'
        assert row['abba'] and row['abef'] and row['pattern'] == PATTERN
        assert row['push_only'] and row['sentinel'] and not row['urma']
        assert row['world_size'] == 16 and row['tokens'] == 256
        assert row['pid'] == identity['pid'] and row['workspace_stable'] and row['binary_stable']
        assert row['jit_entry'] == binary['entry'] and not row['profiled']
        assert not row['output_checked'] and not row['tail_restore_checked']
        assert math.isfinite(row['duration_us']) and row['duration_us'] > 0
        alignment = row['alignment']
        assert alignment['reference_cycle'] > 0 and alignment['release_cycle'] >= alignment['reference_cycle']
        assert alignment['error_bound_cycles'] >= 0
        should_check = spec['block'] == 0
        assert row['payload_checked'] == should_check
        assert row['holes_checked'] == (should_check and row['mode'] != 'A')
        if should_check:
            assert row['mismatch'] == row['nan'] == 0 and row['reduced_output_untouched']
            assert row['mode'] == 'A' or row['holes_untouched']
            checked.add((row['mode'], row['bank']))
    assert checked == {(mode, bank) for mode in MODES for bank in (0, 1)}
    return expected


def summarize(ranks, identities, phase):
    assert set(ranks) == set(identities) == set(range(16)), 'INCOMPLETE_RANK_SET'
    specs = schedule(phase)
    for rank in ranks:
        validate_records(ranks[rank], identities[rank], phase)
        assert identities[rank]['rank'] == rank and all(row['rank'] == rank for row in ranks[rank])
    for spec in specs:
        assert len({ranks[rank][spec['round']]['alignment']['reference_cycle'] for rank in ranks}) == 1, 'UNALIGNED_ROUND'
    measured = [dict(spec, duration_us=max(ranks[rank][spec['round']]['duration_us'] for rank in ranks))
                for spec in specs if spec['measured']]
    blocks = []
    for index in range(0, len(measured), 8):
        rows = measured[index:index + 8]
        assert ''.join(row['mode'] for row in rows) == PATTERN
        means = {mode: statistics.mean(row['duration_us'] for row in rows if row['mode'] == mode) for mode in MODES}
        pairs = {name: dict(delta_us=means[candidate] - means[baseline],
                           delta_percent=100 * (means[candidate] / means[baseline] - 1))
                 for name, (candidate, baseline) in PAIRS.items()}
        blocks.append(dict(block=rows[0]['block'], mode_mean_us=means, pairwise=pairs))
    pairwise = {name: dict(candidate=candidate, baseline=baseline,
        delta_us=distribution(row['pairwise'][name]['delta_us'] for row in blocks),
        delta_percent=distribution(row['pairwise'][name]['delta_percent'] for row in blocks),
        candidate_slower_blocks=sum(row['pairwise'][name]['delta_us'] > 0 for row in blocks))
        for name, (candidate, baseline) in PAIRS.items()}
    modes = {mode: distribution(row['duration_us'] for row in measured if row['mode'] == mode) for mode in MODES}
    by_bank = {mode: {str(bank): distribution(row['duration_us'] for row in measured
        if row['mode'] == mode and row['bank'] == bank) for bank in (0, 1)} for mode in MODES}
    return dict(phase=phase, world_size=16, pattern=PATTERN, modes=modes, by_bank=by_bank,
        paired_blocks=len(blocks), pairwise=pairwise, aligned_launches=len(specs),
        clock_error_us=distribution(row['alignment']['error_bound_cycles'] / 1000 for rows in ranks.values() for row in rows),
        source_payload_fixed=True, workspace_fixed=True, same_binary_within_abef=True,
        round_max_us=measured, blocks=blocks)
