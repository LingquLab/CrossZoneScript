"""Collect old Sentinel warm performance while keeping cold acceptance failed."""
import json
from pathlib import Path, PurePosixPath
import shlex
import sys

import rank_bins
import tilexr1216_ep16 as driver
from node_oldsentinel_ep16 import PINS, TARGETS


def main():
    driver.OUTPUT = Path('D:/1-code/261209_mega/profiling/1216_oldsentinel_ep16')
    driver.REMOTE = PurePosixPath('/home/cyj/combine32-compare/oldsentinel1216/ep16/recipe')
    driver.PINS, driver.TARGETS = PINS, TARGETS
    driver.FILES += ('node_oldsentinel_ep16.py', 'oldsentinel_ep16_controller.py',
                     'oldsentinel_ep16_warm_controller.py')
    driver.NODE_SCRIPT = 'node_oldsentinel_ep16.py'
    driver.EXPORT_PREFIX = 'oldsentinel1216-ep16'
    driver.RECIPE_SUBDIR = 'oldsentinel1216/ep16/recipe'
    receipt = json.loads((driver.OUTPUT / 'setup-receipt.json').read_text(encoding='utf-8'))
    assert len(receipt['nodes']) == 4 and all(row['exit_code'] == 0 for row in receipt['nodes'])
    driver.setup()
    code, rows = driver.relay('python3 ' + str(driver.REMOTE / 'oldsentinel_ep16_warm_controller.py'),
        timeout=3400, label='warm-benchmark')
    assert code in (0, 1, 3), 'WARM_CONTROLLER_EXECUTION_UNCERTAIN'
    report = driver.REMOTE.parent / 'reports/warm-run01'
    reader = 'import json,pathlib\nroot=pathlib.Path(' + repr(str(report)) + ')\n'
    reader += 'p=root/"progress.json"\nprint(json.dumps(dict(completed=json.loads(p.read_text()) if p.exists() else [],nodes=json.loads((root/"nodes.json").read_text()),cold=json.loads((root/"cold-validation-status.json").read_text()))))\n'
    read_code, saved = driver.relay('python3 -c ' + shlex.quote(reader), timeout=40, label='warm-progress')
    assert read_code == 0 and len(saved) == 1, 'WARM_PROGRESS_READ_FAILED'
    saved = saved[0]
    assert saved['cold']['sentinel_cold_status'] == 'FAIL' and saved['cold']['revisions'] == PINS
    (driver.OUTPUT / 'warm-progress.json').write_text(json.dumps(saved, indent=2), encoding='utf-8')
    (driver.OUTPUT / 'cold-validation-status.json').write_text(json.dumps(saved['cold'], indent=2), encoding='utf-8')
    summary = driver.export(saved)
    if summary:
        summary.update(cold_validation=saved['cold'], candidate_acceptance=saved['cold']['candidate_acceptance'])
        (driver.OUTPUT / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
        lines = ['Historical Sentinel EP16 BS256 MTE warm comparison', '',
            'Sentinel 6d29938 cold correctness: FAIL. Warm profiling is checked only on its final iteration.',
            'No kernel changes. Performance uses 10 warmups + 30 measured rounds, three rotated runs per variant.', '']
        lines += [f"{row['variant']}: P50 {row['p50_us']:.3f} us, P95 {row['p95_us']:.3f} us" for row in summary['performance']]
        (driver.OUTPUT / 'REPORT.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    if code == 3:
        print(json.dumps(dict(stage='OLDSENTINEL_WARM_WAITING_OR_BATCH_LIMIT', completed_runs=len(saved['completed']),
            root=str(driver.OUTPUT), sentinel_cold_status='FAIL')), flush=True)
        return 0
    if code:
        errors = [row for row in rows if row.get('stage') in ('EP16_CASE_FAILED', 'EP16_CONTROLLER_ERROR')]
        print('OLDSENTINEL_WARM_FAILED ' + json.dumps(errors, separators=(',', ':'))[:2400], file=sys.stderr)
        return code
    assert len(saved['completed']) == 8 and summary and len(summary['profiling']) == 2
    assert len(summary['performance']) == 2 and all(row['runs'] == 3 and row['samples'] == 90 for row in summary['performance'])
    rank_bins.ROOT = rank_bins.OUTPUT = driver.OUTPUT
    from reparse_core_tracks import check_edge
    check_edge(expected_cases=2, case_pattern='^bs256_mte_(org|sentinel)$', last_rank=15)
    print(json.dumps(dict(stage='OLDSENTINEL_EP16_WARM_COMPLETE', root=str(driver.OUTPUT), nodes=saved['nodes'],
        revisions=PINS, performance=summary['performance'], performance_runs=6, profiling_cases=2,
        bin_files=32, json_files=32, sentinel_cold_status='FAIL', candidate_acceptance=summary['candidate_acceptance'])), flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print('OLDSENTINEL_WARM_ERROR ' + type(error).__name__ + ': ' + str(error)[:500], file=sys.stderr)
        raise SystemExit(1)
