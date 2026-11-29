"""Read compact saved phase evidence without rebuilding or launching workloads."""
import argparse
import json
import pathlib

from ep32_run_bounded_phase import REVISION, receipt_path
from ssh_login import is_selected_green

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
phase = args['phase']
assert phase in ('build', 'api', 'snapshot', 'dispatch', 'final_verify')
if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
receipt = receipt_path(phase)
record = json.loads(receipt.read_text())
assert record['revision'] == REVISION
lines = receipt.with_suffix('.log').read_text(errors='replace').splitlines()
prefixes = ('AssertionError:', 'RuntimeError:', 'OSError:', 'FileNotFoundError:', 'TimeoutError:')
errors = [line for line in lines if line.startswith(prefixes)]
result = {'revision': REVISION[:12], 'phase': phase, 'passed': record['passed'],
          'error': record.get('error'), 'last_error': (errors[-1] if errors else '')[:160]}
if phase in ('api', 'final_verify'):
    observations = pathlib.Path('ep32-api-idle-observations.json')
    if observations.exists():
        data = json.loads(observations.read_text())
        result['idle_checks'] = len(data)
        result['idle_last'] = data[-1]['idle'] if data else []
    summary = pathlib.Path('rdma-api-test-summary.json')
    if summary.exists():
        data = json.loads(summary.read_text())
        result['test_summary_current'] = data.get('revision') == REVISION
        if result['test_summary_current']:
            result['test_passed'] = data.get('passed')
            result['worker_exits'] = [host['exit'] for host in data.get('hosts', [])]
if phase == 'final_verify':
    summary = pathlib.Path('ep32-deepep-rdma-validation-summary.json')
    if summary.exists():
        cases = json.loads(summary.read_text())
        result['completed_bs'] = [case['bs'] for case in cases if all(h['revision'] == REVISION and h['passed'] for h in case['hosts'])]
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) <= 500
print(output)
