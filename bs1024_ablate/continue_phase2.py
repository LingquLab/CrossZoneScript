"""Wait for the active phase-one driver, then run the independent small-BS matrix."""
import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args_path = parser.parse_args().args_file
    args = json.loads(Path(args_path).read_text())
    assert args['phase'] == 2
    root = Path.cwd()
    record = root / 'bs1024-ablate-phase2-continuation.json'
    assert not record.exists(), 'CONTINUATION_ALREADY_SUBMITTED_INSPECT_STATE'
    deadline = time.monotonic() + 4500
    driver_path = root / 'runs/bs1024-ablate-phase1-resume/2/execution/execution.json'
    phase_path = root / 'bs1024-ablate-phase1-full.json'
    while True:
        marker = json.loads((root / 'bs1024-ablate-paused.json').read_text())
        assert marker.get('resume_authorized') and not marker.get('paused'), 'USER_PAUSED_STOP'
        driver = json.loads(driver_path.read_text()) if driver_path.exists() else {}
        phase = json.loads(phase_path.read_text())
        status = {'state': 'WAITING_PHASE1_DRIVER', 'subject_task': 'bs1024-ablate-phase1-resume',
                  'subject_iteration': 2, 'driver_status': driver.get('status'),
                  'phase1_state': phase.get('state'), 'completed_variants': phase.get('completed_variants'),
                  'tests_started': False, 'updated_at_epoch': time.time()}
        record.write_text(json.dumps(status))
        if driver.get('status') in ['EXITED', 'CANCELLED', 'TIMED_OUT', 'FAILED']:
            assert driver['status'] == 'EXITED' and driver.get('exit_code') == 0, 'PHASE1_DRIVER_NOT_SUCCESSFUL'
            assert phase['state'] == 'BATCH_COMPLETE', 'PHASE1_INCOMPLETE'
            assert phase['completed_variants'] == ['main_before', 'cb_reference', 'Base', 'A1', 'A2', 'A3', 'A4', 'Base_after', 'main_after']
            assert len(phase['completed_workers']) == 9
            assert all(len(w['nodes']) == 8 and all(n.get('rc') == 0 and n.get('owned_remaining') == 0 for n in w['nodes']) for w in phase['completed_workers'])
            break
        assert time.monotonic() < deadline, 'PHASE1_WAIT_BUDGET_ENDED'
        time.sleep(10)
    status.update(state='PHASE2_STARTING', tests_started=False, updated_at_epoch=time.time())
    record.write_text(json.dumps(status))
    spec = importlib.util.spec_from_file_location('ablate_checked_phase2', Path(__file__).with_name('run_checked.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.argv = [str(Path(__file__).with_name('run_checked.py')), '--args-file', args_path]
    module.main()
    status.update(state='PHASE2_DRIVER_RETURNED', updated_at_epoch=time.time())
    record.write_text(json.dumps(status))


if __name__ == '__main__':
    main()
