"""Run the first API hardware attempt after a proven zero-launch resource block."""
import json
import pathlib
import runpy

from ep32_run_bounded_phase import REVISION, receipt_path

previous = receipt_path('api')
record = json.loads(previous.read_text())
assert record['revision'] == REVISION and not record['passed']
assert 'API devices did not become stably idle within the bounded wait; no kernel launched' in previous.with_suffix('.log').read_text()
cleanup = json.loads(pathlib.Path('ep32-authorized-cleanup-summary.json').read_text())
assert len(cleanup['cleanup']) == 2 and all(host['stable_idle'] for host in cleanup['cleanup'])
runpy.run_path(str(pathlib.Path(__file__).with_name('ep32_test_rdma_api_ready.py')), run_name='__main__')
