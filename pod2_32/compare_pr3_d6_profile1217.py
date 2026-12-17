"""Retrieve PR3/d6 profiling from the same saved batch; no NPU work."""
import json
from pathlib import Path
import subprocess
import sys

import analyze_castfuse_ep16 as analysis


def main():
    summary_path = analysis.ROOT / 'analysis/summary.json'
    recomputed = not summary_path.is_file()
    if recomputed:
        # The pinned analyzer reads saved trace files and writes derived CPU reports.
        result = subprocess.run([sys.executable, str(Path(analysis.__file__).resolve())],
                                capture_output=True, text=True, timeout=160)
        assert result.returncode == 0, 'SAVED_TRACE_ANALYSIS_FAILED'
        assert not result.stderr.strip(), 'ANALYSIS_STDERR'
        rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
        assert len(rows) == 1 and rows[0]['stage'] == 'CASTFUSE_PROFILE_ANALYSIS_COMPLETE'
    assert summary_path.is_file(), 'ANALYSIS_SUMMARY_MISSING'
    data = summary_path.read_bytes()
    assert len(data) < 2_000_000, 'SUMMARY_SIZE_LIMIT'
    saved = json.loads(data.decode('utf-8-sig'))
    assert saved['revisions'] == analysis.PINS, 'REVISION_IDENTITY'
    assert saved['nodes'] == [66, 67], 'NODE_IDENTITY'
    assert saved['semantics']['new_npu_tests'] == 0, 'ANALYSIS_SCOPE'
    assert saved['semantics']['captures_per_variant'] == 1, 'CAPTURE_COUNT'
    assert len(saved['cases']) == len(saved['performance']) == 3, 'CASE_COUNT'
    assert {case['variant'] for case in saved['cases']} == set(analysis.PINS)
    cases = []
    for case in saved['cases']:
        assert case['revision'] == analysis.PINS[case['variant']], 'CASE_REVISION'
        assert case['ranks'] == 16 and case['bs'] == 256 and case['captures'] == 1
        if case['variant'] in ('original', 'fused'):
            cases.append(analysis.compact(case))
    for row in saved['performance']:
        assert row['revision'] == analysis.PINS[row['variant']], 'PERFORMANCE_REVISION'
        assert row['runs'] == 3 and row['samples'] == 90, 'PERFORMANCE_SAMPLES'
    result = dict(stage='PR3_D6_SAVED_BATCH_COMPARISON', new_npu_tests=0,
        recomputed_from_saved_traces=recomputed, nodes=saved['nodes'],
        revisions={key: analysis.PINS[key] for key in ('original', 'fused')},
        cases=cases,
        performance=[row for row in saved['performance'] if row['variant'] in ('original', 'fused')],
        clocks=[row for row in saved['clocks'] if row['variant'] in ('original', 'fused')],
        semantics=saved['semantics'],
        scope=dict(captures_per_variant=1, ranks_per_capture=16,
                   lanes_per_parity=512, tokens_per_parity=2048,
                   cross_batch_deltas_forbidden=True))
    encoded = json.dumps(result, separators=(',', ':'), allow_nan=False)
    assert len(encoded.encode('utf-8')) < 55000, 'OUTPUT_SIZE_LIMIT'
    print(encoded, flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        # Only script-defined assertion labels cross the boundary on failure.
        detail = str(error) if isinstance(error, AssertionError) else ''
        print('PR3_D6_ANALYSIS_ERROR ' + type(error).__name__ + ' ' + detail, file=sys.stderr)
        raise SystemExit(1)
