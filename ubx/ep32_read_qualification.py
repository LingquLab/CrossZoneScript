"""Read compact revision-bound API and production qualification evidence only."""
import hashlib
import json
import pathlib

from ep32_run_bounded_phase import REVISION, receipt_path
from ssh_login import is_selected_green

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
receipt = json.loads(receipt_path('production_dispatch').read_text())
assert receipt['revision'] == REVISION and receipt['passed']
api = json.loads(pathlib.Path('rdma-api-test-summary.json').read_text())
assert api['revision'] == REVISION and api['passed']
api_stages = [stage for host in api['hosts'] for stage in host['stages']]
assert len(api_stages) == 4 and all(s['passed'] and s['writes'] == 32 for s in api_stages)
suite = json.loads(pathlib.Path('ep32-deepep-rdma-validation-summary.json').read_text())
assert [case['bs'] for case in suite] == [32, 64, 128]
cases = []
for case in suite:
    hosts = case['hosts']
    assert len(hosts) == 2 and all(h['passed'] and h['revision'] == REVISION and h['measured'] == 50 and h['profile'] == 'none' and h['capture_view'] is False and h['device_rdma_api'] == 'deep_ep::rdma' and not h['external_tilexr_library'] for h in hosts)
    assert hosts[0]['artifacts'] == hosts[1]['artifacts']
    cases.append({'bs':case['bs'],'ranks':sum(h['verified_ranks'] for h in hosts),'rank_rounds':sum(h['verified_rank_rounds'] for h in hosts)})
artifacts = suite[0]['hosts'][0]['artifacts']
assert all(host['artifacts'] == artifacts for case in suite for host in case['hosts'])
pathlib.Path('ep32-qualified-artifacts-' + REVISION[:12] + '.json').write_text(json.dumps(artifacts))
result = {'revision':REVISION,'api_stages':len(api_stages),'api_writes':sum(s['writes'] for s in api_stages),'cases':cases,'capture_view':False,'same_binaries':True,'kernel_sha256':artifacts['ubx_dispatch_ep32.o']}
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) <= 500
print(output)
