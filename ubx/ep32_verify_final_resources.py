"""Clean explicitly authorized NPU workloads, choose shared free ports, and qualify once."""
import concurrent.futures
import importlib
import json
import pathlib
import subprocess
import sys
import tempfile

from ep32_run_bounded_phase import REVISION
from ssh_login import ssh_options

api = json.loads(pathlib.Path('rdma-api-test-summary.json').read_text())
assert api['revision'] == REVISION and api['passed']
if not globals().get('SKIP_COMPLETED_CLEANUP', False):
    cleanup = pathlib.Path(__file__).with_name('ep32_clear_npu_workloads.py')
    with tempfile.NamedTemporaryFile('w', suffix='.json', prefix='ep32-cleanup-attempt2-', dir='.', delete=False) as request:
        json.dump({'attempt':2}, request)
    p = subprocess.run([sys.executable, str(cleanup), '--args-file', request.name],
                       capture_output=True, timeout=290)
    pathlib.Path('ep32-final-cleanup2-output.log').write_bytes(p.stdout+p.stderr)
    assert p.returncode == 0, 'Read cleanup2 evidence; do not repeat signals'
    cleaned = json.loads(p.stdout)
    assert len(cleaned['cleanup']) == 2 and all(h['stable_idle'] for h in cleaned['cleanup'])
else:
    cleaned = json.loads(pathlib.Path('ep32-authorized-cleanup-summary.json').read_text())
    assert len(cleaned['cleanup']) == 2 and all(h['stable_idle'] for h in cleaned['cleanup'])
remote = r'''
import json,socket
available=[]
for base in range(10000,28001,600):
 good=True
 for port in range(base,base+520):
  with socket.socket() as probe:
   try:probe.bind(('0.0.0.0',port))
   except OSError:good=False;break
 if good:available.append(base)
print(json.dumps(available))
'''


def ports(host):
    p = subprocess.run(['ssh', *ssh_options(), 'root@'+host, 'python3', '-'],
                       input=remote.encode(), capture_output=True, timeout=35)
    assert p.returncode == 0, 'Common port preflight failed'
    return set(json.loads(p.stdout))


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    sets = list(pool.map(ports, ['90.90.93.86','90.90.93.83']))
shared = sorted(sets[0] & sets[1])
assert len(shared) >= 3, 'Need three available port ranges on both hosts'
suite = importlib.import_module('ep32_test_dispatch_api')
assert suite.REVISION == REVISION and suite.CAPTURE_VIEW is False
results = []
for bs, port in zip((32,64,128), shared[:3]):
    label = 'dispatch-deepep-rdma-final-bs' + str(bs) + '-02'
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(suite.run, index, bs, label, port) for index in range(2)]
        hosts = [future.result() for future in futures]
    assert all(h['passed'] and h['capture_view'] is False and h['revision'] == REVISION for h in hosts)
    assert hosts[0]['artifacts'] == hosts[1]['artifacts']
    results.append({'bs':bs,'hosts':hosts})
    pathlib.Path('ep32-final-qualification-cases.json').write_text(json.dumps(results))
comparisons = json.loads(pathlib.Path('ep32-final-artifact-comparison.json').read_text())
summary = {'revision':REVISION,'api_writes':sum(stage['writes'] for host in api['hosts'] for stage in host['stages']),
           'cases':[{'bs':case['bs'],'ranks':sum(host['verified_ranks'] for host in case['hosts']),
                     'rank_rounds':sum(host['verified_rank_rounds'] for host in case['hosts'])} for case in results],
           'kernel_matches_qualified':all(row['matches_qualified']['ubx_dispatch_ep32.o'] for row in comparisons),
           'same_binaries':True,'capture_view':False,'passed':True}
pathlib.Path('ep32-final-qualification.json').write_text(json.dumps(summary))
print(json.dumps(summary))
