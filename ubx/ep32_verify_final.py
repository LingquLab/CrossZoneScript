"""Verify final source artifacts against qualified kernels, then run API and EP32 cases."""
import concurrent.futures
import importlib
import json
import pathlib
import runpy
import subprocess

from ep32_run_bounded_phase import REVISION, receipt_path
from ssh_login import ssh_options

prior = json.loads(receipt_path('build').read_text())
assert prior['revision'] == REVISION and prior['passed']
remote = r'''
import hashlib,json,pathlib,sys
root=pathlib.Path(sys.argv[1]); build=root/'build/experiments/ubx_dispatch'
reference=pathlib.Path('/root/deepep-rdma-13eee615ad75/build-production/experiments/ubx_dispatch')
cache=(root/'build/CMakeCache.txt').read_text()
assert 'UBX_RDMA_CAPTURE_VIEW:BOOL=OFF' in cache and 'UBX_USE_DEEPEP_RDMA:BOOL=ON' in cache
names=['libdeepep_ep32_transport.so','libubx_dispatch_host.so','ubx_dispatch_hardware_ep32','ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o']
artifacts={name:hashlib.sha256((build/name).read_bytes()).hexdigest() for name in names}
matched={name:artifacts[name]==hashlib.sha256((reference/name).read_bytes()).hexdigest() for name in names}
result={'artifacts':artifacts,'matches_qualified':matched}
(root/'final-artifact-comparison.json').write_text(json.dumps(result))
print(json.dumps(result))
'''


def compare(host):
    p = subprocess.run(['ssh', *ssh_options(), 'root@' + host, 'python3', '-',
                        '/root/deepep-rdma-' + REVISION[:12]], input=remote.encode(), capture_output=True, timeout=30)
    pathlib.Path('ep32-final-artifacts-' + host + '.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0, 'Final artifacts must compile and have the expected flags'
    return json.loads(p.stdout)


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    comparisons = list(pool.map(compare, ['90.90.93.86', '90.90.93.83']))
assert comparisons[0]['artifacts'] == comparisons[1]['artifacts'], 'Final host artifacts differ'
pathlib.Path('ep32-final-artifact-comparison.json').write_text(json.dumps(comparisons))
runpy.run_path(str(pathlib.Path(__file__).with_name('ep32_test_rdma_api_ready.py')), run_name='__main__')
api = json.loads(pathlib.Path('rdma-api-test-summary.json').read_text())
assert api['revision'] == REVISION and api['passed']
suite = importlib.import_module('ep32_test_dispatch_api')
assert suite.REVISION == REVISION and suite.CAPTURE_VIEW is False
suite.main()
cases = json.loads(pathlib.Path('ep32-deepep-rdma-validation-summary.json').read_text())
assert [case['bs'] for case in cases] == [32,64,128]
summary = {'revision':REVISION,'api_writes':sum(stage['writes'] for host in api['hosts'] for stage in host['stages']),
           'cases':[{'bs':case['bs'],'ranks':sum(host['verified_ranks'] for host in case['hosts']),
                     'rank_rounds':sum(host['verified_rank_rounds'] for host in case['hosts'])} for case in cases],
           'kernel_matches_qualified':all(c['matches_qualified']['ubx_dispatch_ep32.o'] for c in comparisons),
           'same_binaries':True,'capture_view':False,'passed':True}
pathlib.Path('ep32-final-qualification.json').write_text(json.dumps(summary))
print(json.dumps(summary))
