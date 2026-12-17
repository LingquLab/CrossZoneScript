"""CPU-only experiment contract and paired ABBA analysis."""
import math
import statistics

PIN = '0d169414b9e080b3e9e487da66ee4caf33557dc7'
PRODUCT_HEAD = 'ed445efbde16d8cf29087a82b9203ed7f57c4997'
SNAPSHOT = 'pushonly1217-tokenmajor'
WORK = 'pushonlyabba1217-tokenmajor-ep16-work'
SUBDIR = 'pushonlyabba1217/ep16/recipe'
PATTERN = 'ABBA'


def schedule(phase):
    assert phase in ('perf', 'profile')
    warmups, blocks = (10, 30) if phase == 'perf' else (2, 1)
    return [dict(round=index, block=index // 4, position=index % 4,
                 mode=PATTERN[index % 4], bank=index % 2,
                 measured=index >= 4 * warmups)
            for index in range(4 * (warmups + blocks))]


def distribution(values):
    ordered = sorted(values)
    assert ordered and all(math.isfinite(value) for value in ordered)
    def percentile(q):
        position = (len(ordered) - 1) * q
        lower = math.floor(position)
        upper = math.ceil(position)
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
    assert identity['metadata_sha256']['A'] != identity['metadata_sha256']['B']
    assert identity['native_hint_token_major'] and identity['kernel_hashes_verified']
    binary = identity['binary_before']
    assert len(binary['sha256']) == 64 and binary['bytes'] > 0
    checked = []
    for row, spec in zip(records, expected):
        assert all(row[key] == value for key, value in spec.items()), 'ABBA_SCHEDULE_MISMATCH'
        assert row['abba'] and row['push_only'] and row['sentinel'] and not row['urma']
        assert row['world_size'] == 16 and row['tokens'] == 256
        assert row['pid'] == identity['pid'] and row['workspace_stable'] and row['binary_stable']
        assert row['jit_entry'] == binary['entry']
        assert row['profiled'] == (phase == 'profile' and spec['measured'])
        assert not row['output_checked'] and not row['tail_restore_checked']
        assert math.isfinite(row['duration_us']) and row['duration_us'] > 0
        alignment = row['alignment']
        assert alignment['reference_cycle'] > 0 and alignment['release_cycle'] >= alignment['reference_cycle']
        assert alignment['error_bound_cycles'] >= 0
        should_check = spec['block'] == 0 or (phase == 'profile' and spec['measured'])
        assert row['payload_checked'] == should_check
        if should_check:
            assert row['mismatch'] == row['nan'] == 0 and row['reduced_output_untouched']
            checked.append((row['mode'], row['bank']))
    assert set(checked) == {('A', 0), ('A', 1), ('B', 0), ('B', 1)}
    return expected


def summarize(ranks, identities, phase):
    assert set(ranks) == set(identities) == set(range(16)), 'INCOMPLETE_RANK_SET'
    specs = schedule(phase)
    for rank in ranks:
        validate_records(ranks[rank], identities[rank], phase)
        assert all(row['rank'] == rank for row in ranks[rank])
    for index, spec in enumerate(specs):
        assert len({ranks[rank][index]['alignment']['reference_cycle'] for rank in ranks}) == 1, 'UNALIGNED_ROUND'
    measured = [dict(spec, duration_us=max(ranks[rank][spec['round']]['duration_us'] for rank in ranks))
                for spec in specs if spec['measured']]
    blocks = []
    for index in range(0, len(measured), 4):
        rows = measured[index:index + 4]
        assert ''.join(row['mode'] for row in rows) == PATTERN
        a = (rows[0]['duration_us'] + rows[3]['duration_us']) / 2
        b = (rows[1]['duration_us'] + rows[2]['duration_us']) / 2
        blocks.append(dict(block=rows[0]['block'], a_us=a, b_us=b,
                           b_minus_a_us=b-a, b_minus_a_percent=100 * (b/a-1)))
    modes = {mode: distribution(row['duration_us'] for row in measured if row['mode'] == mode)
             for mode in 'AB'}
    by_bank = {mode: {str(bank): distribution(row['duration_us'] for row in measured
                    if row['mode'] == mode and row['bank'] == bank) for bank in (0, 1)} for mode in 'AB'}
    errors = [row['alignment']['error_bound_cycles'] / 1000 for rows in ranks.values() for row in rows]
    return dict(phase=phase, world_size=16, pattern=PATTERN, modes=modes, by_bank=by_bank,
        paired_blocks=len(blocks), paired_delta_us=distribution(row['b_minus_a_us'] for row in blocks),
        paired_delta_percent=distribution(row['b_minus_a_percent'] for row in blocks),
        blocks_b_slower=sum(row['b_minus_a_us'] > 0 for row in blocks),
        clock_error_us=distribution(errors), aligned_launches=len(specs),
        source_payload_fixed=True, workspace_fixed=True, same_binary_within_ab=True,
        round_max_us=measured, blocks=blocks)
