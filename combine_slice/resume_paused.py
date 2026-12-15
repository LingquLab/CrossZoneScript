"""Resume only after the read-only checkpoint/occupancy check confirms a clean pause."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args_path = parser.parse_args().args_file
    args = json.loads(Path(args_path).read_text())
    assert args['resume'] is True and args['resume_generation'] == 2
    root = Path.cwd()
    deadline = time.monotonic() + 120
    driver_path = root/'runs/combine-slice-resume-preflight/1/execution/execution.json'
    while True:
        driver = json.loads(driver_path.read_text()) if driver_path.exists() else {}
        if driver.get('status') in ['EXITED', 'CANCELLED', 'TIMED_OUT', 'START_FAILED']:
            assert driver['status'] == 'EXITED' and driver['exit_code'] == 0, 'PREFLIGHT_NOT_SUCCESSFUL'
            break
        assert time.monotonic() < deadline, 'PREFLIGHT_WAIT_BUDGET_ENDED'
        time.sleep(3)
    preflight = json.loads((root/'combine-slice-resume-preflight.json').read_text())
    assert preflight['read_only'] and not preflight['tests_started'] and preflight['cleanup_confirmed']
    checkpoint = preflight['paused_run_checkpoint']
    assert checkpoint['state'] in ['WAITING_IDLE', 'WAITING_IDLE_WINDOW_ENDED', 'FRESH_GATE_NOT_IDLE']
    assert checkpoint['started_npu'] is False and preflight['checkpoint_result_count'] == 0 and preflight['checkpoint_worker_count'] == 0, 'RECOVER_NEW_CHECKPOINT_BEFORE_RESUME'
    stop = json.loads((root/'combine-slice-stop-report.json').read_text())
    assert stop['paused'] and stop['cleanup_confirmed'] and stop['driver_termination_confirmed']
    assert stop['jump_controllers_remaining'] == 0 and len(stop['nodes']) == 8 and all(n['owned_remaining'] == 0 for n in stop['nodes'])
    marker = root/'combine-slice-paused.json'
    old = json.loads(marker.read_text())
    assert old['paused'] and old['resume_authorized'] is False
    assert not (root/'combine-slice-pause-before-resume2.json').exists(), 'RESUME_ALREADY_ATTEMPTED'
    (root/'combine-slice-pause-before-resume2.json').write_text(json.dumps(old))
    marker.write_text(json.dumps(dict(paused=False, resume_authorized=True, user_requested_resume=True,
                                     driver_task='combine-slice-run', driver_iteration=3, resumed_at_epoch=time.time())))
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    spec = importlib.util.spec_from_file_location('slice_resumed_after_pause', here/'run.py')
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    sys.argv = [str(here/'run.py'), '--args-file', args_path]
    runner.main()


if __name__ == '__main__':
    main()
