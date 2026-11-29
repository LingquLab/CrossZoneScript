"""Continue only the unlaunched cases after a successful cleanup and port preflight block."""
import json
import pathlib
import runpy

from ep32_run_bounded_phase import REVISION, receipt_path

prior = receipt_path('final_resources')
receipt = json.loads(prior.read_text())
assert receipt['revision'] == REVISION and not receipt['passed']
assert 'AssertionError: Need three available port ranges on both hosts' in prior.with_suffix('.log').read_text()
runpy.run_path(str(pathlib.Path(__file__).with_name('ep32_verify_final_resources.py')),
               init_globals={'SKIP_COMPLETED_CLEANUP':True}, run_name='__main__')
