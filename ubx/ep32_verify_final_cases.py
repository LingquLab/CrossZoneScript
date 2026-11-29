"""Run a separate final qualification after a recorded IPC bootstrap failure."""
import importlib
import json
import pathlib

from ep32_run_bounded_phase import REVISION, receipt_path

previous = json.loads(receipt_path('final_verify').read_text())
assert previous['revision'] == REVISION and not previous['passed']
api = json.loads(pathlib.Path('rdma-api-test-summary.json').read_text())
assert api['revision'] == REVISION and api['passed']
comparisons = json.loads(pathlib.Path('ep32-final-artifact-comparison.json').read_text())
assert comparisons[0]['artifacts'] == comparisons[1]['artifacts']
assert all(row['matches_qualified']['ubx_dispatch_ep32.o'] and row['matches_qualified']['ubx_dispatch_round_barrier.o'] for row in comparisons)
# Keep the previous case's logs and data. A new label and port distinguish this run.
suite = importlib.import_module('ep32_test_dispatch_api')
assert suite.REVISION == REVISION and suite.CAPTURE_VIEW is False
suite.LABEL_PREFIX = 'dispatch-deepep-rdma-final-bs'
suite.CASE_SUFFIX = '01'
suite.PORT_BASE = 19000
suite.main()
cases = json.loads(pathlib.Path('ep32-deepep-rdma-validation-summary.json').read_text())
assert [case['bs'] for case in cases] == [32,64,128]
summary = {'revision':REVISION,'api_writes':sum(stage['writes'] for host in api['hosts'] for stage in host['stages']),
           'cases':[{'bs':case['bs'],'ranks':sum(host['verified_ranks'] for host in case['hosts']),
                     'rank_rounds':sum(host['verified_rank_rounds'] for host in case['hosts'])} for case in cases],
           'kernel_matches_qualified':True,'same_binaries':True,'capture_view':False,'passed':True}
pathlib.Path('ep32-final-qualification.json').write_text(json.dumps(summary))
print(json.dumps(summary))
