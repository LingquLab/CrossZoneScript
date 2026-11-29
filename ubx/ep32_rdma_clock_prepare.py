"""Check pinned operator/clock artifacts, clear authorized NPU workloads only if busy, plan ports."""
import concurrent.futures
import json
import pathlib
import subprocess
import sys
import tempfile

from ep32_run_bounded_phase import REVISION, claim_owner
from ssh_login import is_selected_green, ssh_options

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
assert claim_owner('clock_perf')['owns']
ROOT = '/root/deepep-rdma-' + REVISION[:12]
builds = json.loads(pathlib.Path('ep32-build-summary-'+REVISION[:12]+'.json').read_text())
assert len(builds) == 2 and all(row['revision'] == REVISION and row['build_exit'] == 0 for row in builds)
assert builds[0]['artifacts'] == builds[1]['artifacts']
KERNEL_SHA = builds[0]['artifacts']['ubx_dispatch_ep32.o']
optimized = json.loads(pathlib.Path('ep32-build-summary-d15ea86ec692.json').read_text())
assert all(row['artifacts']['ubx_dispatch_ep32.o'] == KERNEL_SHA for row in optimized), 'Performance-only Host update changed the kernel'
plan = pathlib.Path('ep32-rdma-clock-plan-'+REVISION[:12]+'.json')
assert not plan.exists(), 'Clock plan exists; do not prepare twice'
inventory = json.loads(pathlib.Path(__file__).with_name('ep32_dispatch_env_list.json').read_text())
assert inventory['version'] == 1 and inventory['defaults']['devices'] == list(range(16))
hosts = [entry['host'] for entry in inventory['environments']]
assert hosts == ['90.90.93.86','90.90.93.83']
remote = r'''
import hashlib,json,pathlib,re,subprocess,sys
root=pathlib.Path(sys.argv[1]); build=root/'build/experiments/ubx_dispatch'
assert (root/'source-revision').read_text().strip()==sys.argv[3]
clock=pathlib.Path('/root/ep32-clock-3c7195b5fc8b')
assert (clock/'runtime/.ubx-clock-revision').read_text().strip()=='3c7195b5fc8bc1584fcb05f891bc32d07e359dff'
assert all((clock/'tools'/name).is_file() for name in ('ubx_clock_calibrate','ubx_clock_wait.o'))
assert 'UBX_USE_DEEPEP_RDMA:BOOL=ON' in (root/'build/CMakeCache.txt').read_text()
assert 'UBX_RDMA_CAPTURE_VIEW:BOOL=OFF' in (root/'build/CMakeCache.txt').read_text()
names=('ubx_dispatch_hardware_ep32','ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','libubx_dispatch_host.so','libdeepep_ep32_transport.so')
artifacts={name:hashlib.sha256((build/name).read_bytes()).hexdigest() for name in names}
assert artifacts['ubx_dispatch_ep32.o']==sys.argv[2]
result={'artifacts':artifacts,'idle':0,'busy':[],'unknown':[]}
for device in range(16):
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=15)
 if p.returncode!=0:result['unknown'].append(device)
 elif re.search(r'Process id\s*:',p.stdout):result['busy'].append(device)
 elif 'No process in device.' in p.stdout:result['idle']+=1
 else:result['unknown'].append(device)
print(json.dumps(result))
'''


def query(host):
    shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
    shell += "python3 - \"$@\" <<'PY'\n" + remote + '\nPY\n'
    p = subprocess.run(['ssh', *ssh_options(), 'root@'+host, 'bash', '-s', '--', ROOT, KERNEL_SHA, REVISION],
                       input=shell.encode(), capture_output=True, timeout=280)
    pathlib.Path('ep32-rdma-clock-preflight-'+host+'.log').write_bytes(p.stdout+p.stderr)
    assert p.returncode == 0, 'Read saved clock preflight logs; no calibration launched'
    return json.loads(p.stdout)


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    checked = list(pool.map(query, hosts))
assert checked[0]['artifacts'] == checked[1]['artifacts']
assert checked[0]['artifacts'] == builds[0]['artifacts']
assert not any(row['unknown'] for row in checked), 'Occupancy indeterminate; no test or cleanup'
if any(row['busy'] for row in checked):
    # Existing explicit authorization covers clearing NPU workloads for our tests.
    with tempfile.NamedTemporaryFile('w', suffix='.json', dir='.', prefix='ep32-opt-cleanup1-', delete=False) as request:
        json.dump({'attempt':1}, request)
    p = subprocess.run([sys.executable, str(pathlib.Path(__file__).with_name('ep32_clear_npu_workloads.py')),
                        '--args-file', request.name], capture_output=True, timeout=290)
    pathlib.Path('ep32-rdma-clock-cleanup.log').write_bytes(p.stdout+p.stderr)
    assert p.returncode == 0, 'Inspect saved candidate cleanup evidence; do not repeat signals'
    cleaned = json.loads(p.stdout)
    assert len(cleaned['cleanup']) == 2 and all(row['stable_idle'] for row in cleaned['cleanup'])
ports_remote = r'''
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
                       input=ports_remote.encode(), capture_output=True, timeout=35)
    assert p.returncode == 0
    return set(json.loads(p.stdout))


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    available = list(pool.map(ports, hosts))
common = sorted(available[0] & available[1])
assert len(common) >= 3, 'Three independent clock port ranges required; no performance launch'
result = {'revision':REVISION,'root':ROOT,'kernel_sha256':KERNEL_SHA,'artifacts':checked[0]['artifacts'],
          'clock_sdk':'3c7195b5fc8bc1584fcb05f891bc32d07e359dff',
          'cases':{str(bs):{'port':port,'label':'rdma-clock-full-bs'+str(bs)+'-01'} for bs,port in zip((32,64,128),common[:3])}}
with plan.open('x') as output:
    json.dump(result,output)
print(json.dumps({'revision':REVISION,'ready':True,'ep_size':32,'clock_sdk':result['clock_sdk'],'batches':[32,64,128]},separators=(',',':')))
