"""Preserve failed cold validation and measure the unchanged warm benchmark."""
import json

import oldsentinel_ep16_controller as cases
import tilexr1216_ep16_controller as controller
from node_oldsentinel_ep16 import PINS, RECIPE, ROOT

COLD = ROOT / 'oldsentinel1216/ep16/reports/run01'
REPORT = ROOT / 'oldsentinel1216/ep16/reports/warm-run01'


def cold_evidence():
    completed = json.loads((COLD / 'progress.json').read_text())
    assert len(completed) == 1 and completed[0]['variant'] == 'original'
    assert completed[0]['phase'] == 'correctness' and completed[0]['revision'] == PINS['original']
    assert completed[0]['output_checked']
    case = 'sentinel-16p-bs256-tilexr1216-oldsentinel-r0-correctness-mte'
    failed = json.loads((COLD / (case + '-results.json')).read_text())
    assert len(failed) == 2 and all(row['revision'] == PINS['sentinel'] for row in failed)
    assert all(row['status'] == 'FAIL' and row['exit_code'] != 0 and row['temporary_mounts'] == 0 for row in failed)
    checks = [{key: sample[key] for key in ('rank', 'iteration', 'bank', 'mismatch', 'nan', 'tail_mismatch')}
        for row in failed for sample in row.get('samples', [])]
    assert checks and any(row['mismatch'] or row['nan'] or row['tail_mismatch'] for row in checks)
    return dict(original_cold_status='PASS', sentinel_cold_status='FAIL', revisions=PINS,
        case=case, output_checks=checks, evidence_file=str(COLD / (case + '-results.json')),
        candidate_acceptance='FAIL: exact historical Sentinel has cold-start output errors')


def main():
    evidence = cold_evidence()
    REPORT.mkdir(parents=True, exist_ok=True)
    path = REPORT / 'cold-validation-status.json'
    if path.exists():
        assert json.loads(path.read_text()) == evidence
    else:
        path.write_text(json.dumps(evidence, indent=2))
    pair = json.loads((COLD / 'nodes.json').read_text())
    selected = REPORT / 'nodes.json'
    if selected.exists():
        assert json.loads(selected.read_text()) == pair
    else:
        selected.write_text(json.dumps(pair))
    print(json.dumps(dict(stage='PRESERVED_OLDSENTINEL_COLD_FAILURE', **evidence)), flush=True)
    warm_cases = [row for row in cases.configurations() if row['phase'] in ('profile', 'perf')]
    assert len(warm_cases) == 8
    controller.PINS, controller.RECIPE, controller.REPORT = PINS, RECIPE, REPORT
    controller.NODE_SCRIPT = 'node_oldsentinel_ep16.py'
    controller.configurations = lambda: warm_cases
    return controller.execute()


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(stage='EP16_CONTROLLER_ERROR', error=type(error).__name__,
            detail=str(error)[:350])), flush=True)
        raise SystemExit(1)
