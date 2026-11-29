"""Verify all production cases once, using the candidate's separate port ranges."""
import concurrent.futures
import json
import pathlib

from ep32_run_bounded_phase import REVISION
import ep32_test_dispatch_api as suite

plan = json.loads(pathlib.Path('ep32-rdma-clock-plan-'+REVISION[:12]+'.json').read_text())
api = json.loads(pathlib.Path('rdma-api-test-summary.json').read_text())
assert plan['revision'] == api['revision'] == suite.REVISION == REVISION
assert api['passed'] and not suite.CAPTURE_VIEW and suite.PROFILE == 'none' and suite.MEASURED == 50
result_path = pathlib.Path('ep32-opt-qualification-'+REVISION[:12]+'.json')
assert not result_path.exists(), 'Inspect previous qualification effects; do not replay'
cases = []
for bs in (32, 64, 128):
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(suite.run, index, bs, 'dispatch-opt-bs'+str(bs)+'-01',
                               plan['qualification_ports'][str(bs)]) for index in range(2)]
        hosts = [future.result() for future in futures]
    assert all(host['passed'] and host['revision'] == REVISION and host['capture_view'] is False for host in hosts)
    assert all(host['artifacts'] == plan['artifacts'] for host in hosts)
    cases.append({'bs': bs, 'hosts': hosts})
    result_path.write_text(json.dumps({'revision': REVISION, 'passed': False, 'completed_cases': cases}))
result = {'revision': REVISION, 'passed': True, 'cases': cases,
          'api_writes': sum(stage['writes'] for host in api['hosts'] for stage in host['stages'])}
result_path.write_text(json.dumps(result))
print(json.dumps({'revision':REVISION, 'passed':True, 'api_writes':result['api_writes'],
                  'cases':[{'bs':case['bs'],'ranks':sum(host['verified_ranks'] for host in case['hosts']),
                            'rank_rounds':sum(host['verified_rank_rounds'] for host in case['hosts'])}
                           for case in cases]},separators=(',',':')))
