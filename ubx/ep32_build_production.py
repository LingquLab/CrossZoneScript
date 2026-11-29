"""Compile the same verified source separately with diagnostic capture disabled."""
import concurrent.futures
import json
import pathlib
import subprocess

from ep32_run_bounded_phase import REVISION, receipt_path
from ssh_login import ssh_options

prior = json.loads(receipt_path('snapshot').read_text())
assert prior['revision'] == REVISION and prior['passed']
root = '/root/deepep-rdma-' + REVISION[:12]
remote = r'''
import json,pathlib,subprocess,sys
root=pathlib.Path(sys.argv[1]); claim=root/'production-build.claim'
with claim.open('x') as stream:stream.write('same pinned source; UBX_RDMA_CAPTURE_VIEW=OFF\n')
command=['cmake','-S',str(root/'source'),'-B',str(root/'build-production'),'-DDEEPEP_BUILD_UBX_DISPATCH_ONLY=ON','-DUBX_BUILD_HARDWARE_TESTS=ON','-DUBX_USE_DEEPEP_RDMA=ON','-DUBX_RDMA_CAPTURE_VIEW=OFF','-DASCEND_DRIVER_PATH=/usr/local/Ascend/driver','-DCMAKE_BUILD_TYPE=Release','-DUBX_SHMEM_ROOT=/root/deepep-shmem-b41a8fa560b0/source/install/shmem']
with (root/'production-configure.log').open('xb') as log:
 configured=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=90).returncode
built=None
if configured==0:
 with (root/'production-build.log').open('xb') as log:
  built=subprocess.run(['cmake','--build',str(root/'build-production'),'--target','ubx_dispatch_hardware_ep32','-j4'],stdout=log,stderr=subprocess.STDOUT,timeout=360).returncode
result={'configure_exit':configured,'build_exit':built,'capture_view':False,'passed':configured==0 and built==0}
(root/'production-build.json').write_text(json.dumps(result))
print(json.dumps(result))
'''


def build(host):
    shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
    shell += "python3 - \"$@\" <<'PY'\n" + remote + '\nPY\n'
    p = subprocess.run(['ssh', *ssh_options(), 'root@' + host, 'bash', '-s', '--', root],
                       input=shell.encode(), capture_output=True, timeout=480)
    pathlib.Path('ep32-production-build-' + host + '.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0, 'Read saved production build evidence; do not rebuild automatically'
    return {'host':host, **json.loads(p.stdout)}


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(build, ['90.90.93.86','90.90.93.83']))
pathlib.Path('ep32-production-build-summary.json').write_text(json.dumps(results))
print(json.dumps({'production_build':results}))
assert all(result['passed'] for result in results)
