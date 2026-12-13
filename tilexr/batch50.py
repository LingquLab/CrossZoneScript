"""Partition the remaining upstream case IDs into batches of fifty."""
from matrix import SUITES, case_id, enumerate_cases


def make_batches(src, passed):
    cases = [(suite, case_id(case)) for suite in SUITES for case in enumerate_cases(src, suite)]
    all_ids = {cid for _,cid in cases}
    if len(all_ids) != len(cases) or not set(passed) <= all_ids:
        raise ValueError("case inventory and earlier results disagree")
    pending = [{"suite":suite,"id":cid} for suite,cid in cases if cid not in passed]
    return [pending[start:start+50] for start in range(0,len(pending),50)]
