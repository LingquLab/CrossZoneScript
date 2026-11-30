"""Fetch a published immutable candidate locally, SCP it, then compile on both servers."""
import concurrent.futures
import json
import pathlib
import subprocess
from ssh_login import ssh_options
import tempfile

REVISION = 'bb044335ad4ca2133c1858523a624f8e5f2792ff'
HOSTS = ['90.90.93.86', '90.90.93.83']
REMOTE_ROOT = '/root/deepep-rdma-' + REVISION[:12]
root = pathlib.Path(tempfile.mkdtemp(prefix='ep32-candidate-', dir='.')).resolve()
archive = root / 'source.tar.gz'
log = root / 'git.log'


def local(argv):
    with log.open('ab') as f:
        subprocess.run(argv, stdout=f, stderr=f, check=True, timeout=120)


# Reuse a task-owned green cache with the already-built optimization commit.
# Fetch/archive still run on green; the lab servers receive only the tarball.
candidate = None
for path in pathlib.Path.cwd().glob('ep32-candidate-*/source'):
    if not (path / '.git').is_dir():
        continue
    origin = subprocess.run(['git','-C',str(path),'remote','get-url','origin'],
                            capture_output=True,text=True,timeout=15)
    known = subprocess.run(['git','-C',str(path),'rev-parse','--verify',
                            'd15ea86ec692d53a0d856ec5786355f8d2513bf3^{commit}'],
                           capture_output=True,text=True,timeout=15)
    if origin.returncode == known.returncode == 0 and origin.stdout.strip() == 'https://github.com/Choasp/DeepEP.git':
        candidate = path.resolve()
        break
assert candidate is not None, 'Existing green optimization source cache is missing'
# Command-local TLS bypass is authorized for these GitHub downloads.
local(['git','-C',str(candidate),'-c','http.sslVerify=false',
       '-c','http.lowSpeedLimit=1','-c','http.lowSpeedTime=25',
       'fetch','--no-tags','origin','feat/ubx-ep32-native-dispatch'])
actual = subprocess.check_output(['git', '-C', str(candidate), 'rev-parse', REVISION + '^{commit}'], text=True).strip()
assert actual == REVISION
local(['git', '-C', str(candidate), 'archive', '--format=tar.gz', '-o', str(archive), REVISION])

BUILD = '''set -e
task_root="$1"
mkdir -p "$task_root/source"
exec >"$task_root/setup.log" 2>&1
tar -xzf "$task_root/source.tar.gz" -C "$task_root/source"
printf '%s\n' "$2" > "$task_root/source-revision"
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake -S "$task_root/source" -B "$task_root/build" -DDEEPEP_BUILD_UBX_DISPATCH_ONLY=ON -DUBX_BUILD_HARDWARE_TESTS=ON -DUBX_USE_DEEPEP_RDMA=ON -DUBX_RDMA_CAPTURE_VIEW=OFF -DASCEND_DRIVER_PATH=/usr/local/Ascend/driver -DCMAKE_BUILD_TYPE=Release -DUBX_SHMEM_ROOT=/root/deepep-shmem-b41a8fa560b0/source/install/shmem >"$task_root/configure.log" 2>&1
cmake --build "$task_root/build" --target ubx_dispatch_hardware_ep32 -j4 >"$task_root/build.log" 2>&1
'''
topology_script = r"""
import json, pathlib, xml.etree.ElementTree as ET
out = {}
p = pathlib.Path('/etc/hccl_rootinfo.json')
out['rootinfo_exists'] = p.exists()
if p.exists():
    data = json.loads(p.read_text())
    out['rdma_addresses'] = [{'device': r.get('device_id'), 'addresses': [a.get('addr') for l in r.get('level_list', []) if l.get('net_type') == 'CLOS' for a in l.get('rank_addr_list', []) if a.get('plane_id') != 'plane_uboe' and a.get('addr_type') in ('IPV4', 'IPV6', 'IPv4', 'IPv6', 'IP')] } for r in data.get('rank_list', [])][:32]
p = pathlib.Path('/var/run/ascend-topologyd/virtualTopology.xml')
out['virtual_topology_exists'] = p.exists()
if p.exists():
    data = ET.fromstring(p.read_text())
    out['devices'] = [{'type': n.tag, 'attributes': {k:v for k,v in n.attrib.items() if k.lower() in ('name', 'chipphyid', 'bdf', 'type', 'devname', 'netdev', 'id')}} for n in data.iter() if n.tag.lower() in ('npu', 'nic', 'hca')][:64]
print(json.dumps(out))
"""


def deploy(host):
    ssh = ['ssh', *ssh_options(), 'root@' + host]
    subprocess.run(ssh + ['mkdir', '-p', REMOTE_ROOT], capture_output=True, check=True, timeout=25)
    p = subprocess.run(['scp', *ssh_options(), archive.relative_to(pathlib.Path.cwd()).as_posix(),
        'root@' + host + ':' + REMOTE_ROOT + '/source.tar.gz'], capture_output=True, timeout=120)
    assert p.returncode == 0, 'SCP failed on ' + host
    p = subprocess.run(ssh + ['bash', '-s', '--', REMOTE_ROOT, REVISION], input=BUILD.encode('utf-8'),
                       capture_output=True, timeout=420)
    topology = subprocess.run(ssh + ['python3', '-'], input=topology_script,
                             capture_output=True, text=True, timeout=90)
    result = {'host': host, 'revision': REVISION, 'remote_root': REMOTE_ROOT, 'build_exit': p.returncode,
              'topology_exit': topology.returncode, 'setup_diagnostic': p.stderr.decode('utf-8', errors='replace')[:1200]}
    if topology.returncode == 0:
        result['topology'] = json.loads(topology.stdout)
    if p.returncode != 0:
        result['build_error'] = 'Inspect remote configure.log/build.log; candidate was not launched'
    else:
        metadata = '''import hashlib,json,pathlib,sys
root=pathlib.Path(sys.argv[1]);assert (root/'source-revision').read_text().strip()==sys.argv[2]
build=root/'build/experiments/ubx_dispatch'
names=('ubx_dispatch_hardware_ep32','ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','libubx_dispatch_host.so','libdeepep_ep32_transport.so')
print(json.dumps({name:hashlib.sha256((build/name).read_bytes()).hexdigest() for name in names}))
'''
        checked = subprocess.run(ssh + ['python3', '-', REMOTE_ROOT, REVISION], input=metadata.encode(),
                                 capture_output=True, timeout=30)
        assert checked.returncode == 0, 'Cannot bind built artifacts to the candidate'
        result['artifacts'] = json.loads(checked.stdout)
    return result


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(deploy, HOSTS))
if all(r['build_exit'] == 0 for r in results):
    assert results[0]['artifacts'] == results[1]['artifacts'], 'Different candidate artifacts across hosts'
pathlib.Path('ep32-build-summary-' + REVISION[:12] + '.json').write_text(json.dumps(results), encoding='utf-8')
print(json.dumps({'download_tls': 'GitHub fetch only: command-local sslVerify=false', 'results': results}))
if not all(r['build_exit'] == 0 and r['topology_exit'] == 0 for r in results):
    raise SystemExit(1)
