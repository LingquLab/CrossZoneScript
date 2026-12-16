"""Check whether all 8 local ranks on one node finished a 64P BS256 run cleanly."""
import math

COMMITS = {
    'm128_v0': '409f609c672d16b368ea97001daa91b7e8c94012',
    'dual_v5': '7e9a9c3ddecabe36d62d71e38733820bd808ba03',
}


def finished(rows, node, branch, bs):
    expected_commit = COMMITS.get(branch)
    return (
        len(rows) == 8
        and {r.get('rank') for r in rows} == set(range(node * 8, (node + 1) * 8))
        and all(
            r.get('pass_')
            and r.get('stage') == 'complete'
            and r.get('commit') == expected_commit
            and r.get('branch') == branch
            and r.get('bs') == bs
            and r.get('world') == 64
            and r.get('output_verified_after_measurement')
            and r.get('verified_aligned_launches') == 106
            and len(r.get('durations_us', [])) == 50
            and len(r.get('clock_samples', [])) == 50
            and all(math.isfinite(v) and v > 0 for v in r['durations_us'])
            and r.get('correctness', {}).get('mte_reference') == 'PASS'
            for r in rows
        )
    )
