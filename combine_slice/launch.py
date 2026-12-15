"""Wait for the CPU deployment receipt, then execute the complete bounded benchmark."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args_file = parser.parse_args().args_file
    root = Path.cwd()
    output = root / 'combine-slice-launch-state.json'
    assert not output.exists(), 'LAUNCH_ALREADY_SUBMITTED_INSPECT_STATE'
    deadline = time.monotonic() + 900
    driver_path = root / 'runs/combine-slice-deploy/1/execution/execution.json'
    while True:
        driver = json.loads(driver_path.read_text()) if driver_path.exists() else {}
        output.write_text(json.dumps(dict(state='WAITING_CPU_DEPLOY', tests_started=False,
                                         driver_status=driver.get('status'), updated_at_epoch=time.time())))
        if driver.get('status') in ['EXITED', 'FAILED', 'CANCELLED', 'TIMED_OUT']:
            assert driver['status'] == 'EXITED' and driver.get('exit_code') == 0, 'DEPLOY_NOT_SUCCESSFUL'
            break
        assert time.monotonic() < deadline, 'CPU_DEPLOY_WAIT_BUDGET_ENDED'
        time.sleep(3)
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    spec = importlib.util.spec_from_file_location('slice_matrix_runner', here / 'run.py')
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    sys.argv = [str(here / 'run.py'), '--args-file', args_file]
    output.write_text(json.dumps(dict(state='RUNNER_STARTING', tests_started=False, updated_at_epoch=time.time())))
    runner.main()
    output.write_text(json.dumps(dict(state='DRIVER_RETURNED', updated_at_epoch=time.time())))


if __name__ == '__main__':
    main()
