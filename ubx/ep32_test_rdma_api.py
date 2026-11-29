"""Verify real single-SGE and four-SGE writes using the published probe, once."""
import concurrent.futures
import json
import pathlib
import subprocess
from ssh_login import ssh_options

REVISION = 'd15ea86ec692d53a0d856ec5786355f8d2513bf3'
ROOT = '/root/deepep-rdma-' + REVISION[:12]
SDK = '/root/deepep-shmem-b41a8fa560b0/source/install/shmem'
LABEL = 'rdma-single-sgl-01'
PORT = json.loads(pathlib.Path('ep32-rdma-clock-plan-'+REVISION[:12]+'.json').read_text())['api_port']
inventory = json.loads(pathlib.Path(__file__).with_name('rdma_probe_env_list.json').read_text())
assert inventory['version'] == 1 and inventory['defaults']['devices'] == [0]
HOSTS = [entry['host'] for entry in inventory['environments']]
GID_INDICES = [entry['gid_index'] for entry in inventory['environments']]

PREFLIGHT = r'''
import hashlib,ipaddress,json,pathlib,socket,subprocess,sys
root=pathlib.Path(sys.argv[1]); port=int(sys.argv[2]); label=sys.argv[3]
assert not (root/(label+'.log')).exists(), 'Existing test evidence; do not replay'
gid_index=int(sys.argv[4]); expected_ip=ipaddress.IPv4Address(sys.argv[5])
gid_root=pathlib.Path('/sys/class/infiniband/hrn5_0/ports/1')
gid=ipaddress.IPv6Address((gid_root/'gids'/str(gid_index)).read_text().strip())
assert gid.ipv4_mapped==expected_ip, 'GID does not match the QP IPv4 address'
assert (gid_root/'gid_attrs/types'/str(gid_index)).read_text().strip()=='RoCE v2'
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=15)
assert p.returncode==0 and 'No process in device.' in p.stdout, 'Device0 busy or indeterminate'
with socket.socket() as probe:
 probe.bind(('0.0.0.0',port))
build=root/'build/experiments/ubx_dispatch'
artifacts={name:hashlib.sha256((build/name).read_bytes()).hexdigest() for name in ['deepep_rdma_probe.o','deepep_rdma_hardware']}
p=subprocess.run(['ldd',str(build/'deepep_rdma_hardware')],capture_output=True,text=True,timeout=15)
assert p.returncode==0 and 'not found' not in p.stdout, 'Unresolved probe dependency'
print(json.dumps({'device':0,'idle':True,'gid_index':gid_index,'rdma_ip':str(expected_ip),'artifacts':artifacts}))
'''

REMOTE = r'''
import json,os,pathlib,subprocess,sys,time
root=pathlib.Path(sys.argv[1]); rank=int(sys.argv[2]); endpoint=sys.argv[3]; label=sys.argv[4]; gid_index=sys.argv[5]
log=root/(label+'.log'); receipt=root/(label+'.json')
assert not log.exists() and not receipt.exists(), 'Prior test evidence exists'
build=root/'build/experiments/ubx_dispatch'
command=[str(build/'deepep_rdma_hardware'),str(rank),'0',gid_index,endpoint,str(build/'deepep_rdma_probe.o')]
os.environ['SHMEM_LOG_PATH']=str(root/(label+'-sdk'))
os.environ['SHMEM_LOG_LEVEL']='INFO'
started=time.time()
with log.open('xb') as output:
 try:
  p=subprocess.run(command,stdout=output,stderr=subprocess.STDOUT,timeout=240)
  code=p.returncode
 except subprocess.TimeoutExpired:
  code=124
stages=[]
for line in log.read_text(errors='replace').splitlines():
 if line.startswith('{'):
  try: stages.append(json.loads(line))
  except json.JSONDecodeError: pass
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=15)
idle=p.returncode==0 and 'No process in device.' in p.stdout
passed=code==0 and idle and len(stages)==2 and {s.get('sges') for s in stages}=={1,4} and all(s.get('passed') and s.get('rank')==rank and s.get('writes')==32 for s in stages)
result={'started_at':started,'ended_at':time.time(),'rank':rank,'exit':code,'passed':passed,'device0_idle_after':idle,'stages':stages,'log':str(log)}
receipt.write_text(json.dumps(result))
print(json.dumps(result))
'''


def ssh(host, script, args, timeout):
    return subprocess.run(['ssh', *ssh_options(),
        'root@' + host, 'bash', '-s', '--', *args], input=script.encode(), capture_output=True, timeout=timeout)


def prepare(host):
    shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
    shell += 'export LD_LIBRARY_PATH="' + SDK + '/lib:${LD_LIBRARY_PATH:-}"\n'
    shell += "python3 - \"$@\" <<'PY'\n" + PREFLIGHT + '\nPY\n'
    entry = next(e for e in inventory['environments'] if e['host'] == host)
    p = ssh(host, shell, [ROOT, str(PORT), LABEL, str(entry['gid_index']), entry['rdma_ip']], 60)
    pathlib.Path('rdma-api-preflight-' + host + '.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0, 'Preflight failed on ' + host
    return json.loads(p.stdout)


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    preflight = list(pool.map(prepare, HOSTS))
assert preflight[0]['artifacts'] == preflight[1]['artifacts'], 'Different probe binaries across hosts'


def run(index):
    shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
    shell += 'export LD_LIBRARY_PATH="' + SDK + '/lib:${LD_LIBRARY_PATH:-}"\n'
    shell += "python3 - \"$@\" <<'PY'\n" + REMOTE + '\nPY\n'
    p = ssh(HOSTS[index], shell, [ROOT, str(index), 'tcp://' + HOSTS[0] + ':' + str(PORT), LABEL, str(GID_INDICES[index])], 285)
    pathlib.Path('rdma-api-test-' + str(index) + '-ssh.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0, 'Test helper failed on ' + HOSTS[index]
    return json.loads(p.stdout)


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(run, range(2)))
summary = {'revision': REVISION, 'passed': all(r['passed'] for r in results),
           'preflight': preflight, 'hosts': results,
           'scope': 'Host bootstrap synchronization; no SDK device send/poll/quiet/barrier call; own QP1/QP2 sends'}
pathlib.Path('rdma-api-test-summary.json').write_text(json.dumps(summary), encoding='utf-8')
print(json.dumps(summary))
assert summary['passed'], 'Inspect saved test logs; no automatic replay'
