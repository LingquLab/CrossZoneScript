"""Run the gain-triggered full-BS matrix after the independent phase two releases NPUs."""
import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path

VARIANTS = [
    {'name': 'A5_priority', 'env': {'DG_PUSH_MODE': '1'}},
    {'name': 'A5_priority_no_stagger', 'env': {'DG_PUSH_MODE': '1', 'DG_DISPATCH_STAGGER': '0'}},
    {'name': 'A5_priority_no_early', 'env': {'DG_PUSH_MODE': '1', 'DG_PUSH_EARLY_SUBMIT': '0'}},
    {'name': 'A5_rowwise_control', 'env': {'DG_PUSH_MODE': '2'}},
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text())
    assert args['phase'] == 3 and args['variants'] == VARIANTS
    root = Path.cwd()
    prerequisite_iteration = args.get('prerequisite_iteration', 1)
    assert prerequisite_iteration in [1, 2, 3]
    suffix = '-resume' + str(prerequisite_iteration - 1) if prerequisite_iteration > 1 else ''
    record = root / ('bs1024-ablate-phase3-continuation' + suffix + '.json')
    assert not record.exists(), 'CONTINUATION_ALREADY_SUBMITTED_INSPECT_STATE'
    phase1 = json.loads((root / 'bs1024-ablate-phase1-full.json').read_text())
    assert phase1['state'] == 'BATCH_COMPLETE'
    rows = {row['variant']: row for row in phase1['results']}
    assert len(rows) == 9 and all(row['correctness'] and row['bitwise_reference'] for row in rows.values())
    gain = min(rows['Base']['p50_us'], rows['Base_after']['p50_us']) - rows['A3']['p50_us']
    drift = abs(rows['Base']['p50_us'] - rows['Base_after']['p50_us'])
    assert gain >= 5 and gain > drift and rows['A3']['p95_us'] < min(rows['Base']['p95_us'], rows['Base_after']['p95_us']), 'NO_CONFIRMED_A3_GAIN'
    deadline = time.monotonic() + 9000
    driver_path = root / 'runs/bs1024-ablate-phase2' / str(prerequisite_iteration) / 'execution/execution.json'
    phase_path = root / 'bs1024-ablate-phase2-full.json'
    while True:
        marker = json.loads((root / 'bs1024-ablate-paused.json').read_text())
        assert marker.get('resume_authorized') and not marker.get('paused'), 'USER_PAUSED_STOP'
        driver = json.loads(driver_path.read_text()) if driver_path.exists() else {}
        phase = json.loads(phase_path.read_text()) if phase_path.exists() else {}
        status = {'state': 'WAITING_PHASE2_DRIVER', 'subject_task': 'bs1024-ablate-phase2',
                  'subject_iteration': prerequisite_iteration, 'driver_status': driver.get('status'),
                  'phase2_state': phase.get('state'), 'completed_variants': phase.get('completed_variants'),
                  'a3_gain_us': gain, 'base_drift_us': drift,
                  'tests_started': False, 'updated_at_epoch': time.time()}
        record.write_text(json.dumps(status))
        if driver.get('status') in ['EXITED', 'CANCELLED', 'TIMED_OUT', 'FAILED']:
            assert driver['status'] == 'EXITED' and driver.get('exit_code') == 0, 'PHASE2_DRIVER_NOT_SUCCESSFUL'
            assert phase['state'] == 'BATCH_COMPLETE', 'PHASE2_INCOMPLETE'
            assert phase['completed_variants'] == ['Base_small', 'B_lookahead1', 'B_lookahead0', 'B_nz64', 'meta_subtimer13']
            assert len(phase['completed_workers']) == 5
            assert all(len(w['nodes']) == 8 and all(n.get('rc') == 0 and n.get('owned_remaining') == 0 for n in w['nodes']) for w in phase['completed_workers'])
            break
        assert time.monotonic() < deadline, 'PHASE2_WAIT_BUDGET_ENDED'
        time.sleep(10)
    status.update(state='PHASE3_STARTING', updated_at_epoch=time.time())
    record.write_text(json.dumps(status))
    checked_args = root / 'bs1024-ablate-phase3-checked-args.json'
    checked_args.write_text(json.dumps(args))
    spec = importlib.util.spec_from_file_location('ablate_checked_phase3', Path(__file__).with_name('run_checked.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.argv = [str(Path(__file__).with_name('run_checked.py')), '--args-file', str(checked_args)]
    module.main()
    status.update(state='PHASE3_DRIVER_RETURNED', updated_at_epoch=time.time())
    record.write_text(json.dumps(status))


if __name__ == '__main__':
    main()
