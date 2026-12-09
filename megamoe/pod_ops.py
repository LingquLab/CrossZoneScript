#!/usr/bin/env python3
# 功能：经既有 tssh 入口分发本任务产物，检查 CPU 侧依赖；不启动 NPU 测试。
# 参数来自 Bridge 的 args.json；详细输出仅保存在绿区任务目录。
import argparse
import base64
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import time


def records(text):
    return [json.loads(line) for line in text.splitlines() if line.startswith('{')]


class Operations:
    def __init__(self, args):
        self.args = args
        self.state = Path.cwd() / 'pod64-preflight'
        self.workspace = Path(args['workspace'])
        self.remote_root = args['remote_root']
        self.image = args['image']

    def call(self, code, *, cluster='megamoe-pod64', payload=None, timeout=120, label):
        inventory = 'builder-cluster.json' if cluster == 'builder' else 'clusters.json'
        argv = ['cmd.exe', '/d', '/c', str(self.workspace / 'TileXR-pr-268/tools/tssh/tssh.cmd'),
                '-c', str(self.state / inventory), '-C', cluster, '--connect-timeout', '8',
                '--timeout', str(timeout), '-I', '--', 'python3']
        if payload is None:
            argv.append('-')
            payload = code.encode()
        else:
            encoded = base64.b64encode(code.encode()).decode()
            argv += ['-c', f'exec(__import__("base64").b64decode("{encoded}"))']
        env = os.environ.copy()
        env['PYTHONUTF8'] = '1'
        result = subprocess.run(argv, input=payload, capture_output=True, env=env, timeout=timeout + 30)
        output = result.stdout.decode('utf-8', errors='replace')
        (self.state / f'{label}.log').write_text(output, encoding='utf-8')
        assert result.returncode == 0, f'{label}: tssh exit {result.returncode}; inspect saved log'
        assert not result.stderr, f'{label}: local stderr; inspect saved execution capture'
        return records(output)

    def stage_runtime(self):
        code = '''import base64,hashlib,io,json,tarfile
from pathlib import Path
work=Path(REMOTE_ROOT)
buffer=io.BytesIO()
with tarfile.open(fileobj=buffer,mode='w:gz',dereference=True) as archive:
 for relative in ('output/install','output/wheels','output/kernel'):
  for path in sorted((work/relative).rglob('*')):
   if path.is_file():archive.add(path,arcname=path.relative_to(work).as_posix(),recursive=False)
 for name in ('libstdc++.so.6','libgcc_s.so.1'):
  path=(work/'toolchain/lib'/name).resolve();assert path.is_file()
  archive.add(path,arcname='output/compiler-runtime/'+name,recursive=False)
body=buffer.getvalue()
print(json.dumps(dict(payload=base64.b64encode(body).decode(),sha256=hashlib.sha256(body).hexdigest(),bytes=len(body))))
'''.replace('REMOTE_ROOT', repr(self.remote_root))
        entries = self.call(code, cluster='builder', timeout=60, label='runtime-bundle-fetch')
        assert len(entries) == 1
        bundle = entries[0]
        body = base64.b64decode(bundle.pop('payload'))
        assert hashlib.sha256(body).hexdigest() == bundle['sha256']
        (self.state / 'compiled-runtime.tar.gz').write_bytes(body)
        code = '''import hashlib,io,json,subprocess,sys,tarfile
from pathlib import Path
work=Path(REMOTE_ROOT)
body=sys.stdin.buffer.read(150000000);assert hashlib.sha256(body).hexdigest()==ARCHIVE_SHA
with tarfile.open(fileobj=io.BytesIO(body),mode='r:gz') as archive:
 for member in archive:
  path=Path(member.name)
  assert member.isfile() and not path.is_absolute() and '..' not in path.parts and path.parts[0]=='output'
  target=work/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(archive.extractfile(member).read())
prefix=work/'output'
wheels=list((prefix/'wheels').glob('*.whl'));assert len(wheels)==1
assert hashlib.sha256(wheels[0].read_bytes()).hexdigest()==WHEEL_SHA
probe=PROBE
command=['docker','run','--rm','--runtime=runc','--network=none','-e','ASCEND_VISIBLE_DEVICES=void','-v',str(work)+':/work']
driver=Path('/usr/local/Ascend/driver')
if driver.is_dir():command+=['-v',str(driver)+':/usr/local/Ascend/driver:ro']
command += [IMAGE,'bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1; export LD_LIBRARY_PATH=/work/output/compiler-runtime:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH}; exec python3 -c "$1"','bash',probe]
r=subprocess.run(command,capture_output=True,text=True,timeout=90)
(work/'runtime-cpu.log').write_text(r.stdout+'\\n'+r.stderr)
report={'tests_started':False,'runtime_archive_sha256':ARCHIVE_SHA,'wheel_sha256':WHEEL_SHA,'cpu_probe_exit':r.returncode}
if r.returncode==0:report['cpu_probe']=json.loads(r.stdout)
else:report['diagnostics']=[s[:300] for s in r.stderr.splitlines() if 'Error' in s or 'not found' in s][-3:]
report['host_tools']={name:__import__('shutil').which(name) for name in ('mindcluster-tools','mpirun','mpiexec')}
report['mpi_candidates']=[]
for pattern in ('/usr/local/*/bin/mpirun','/usr/lib64/openmpi/bin/mpirun','/opt/*/bin/mpirun','/root/*/bin/mpirun','/usr/local/Ascend/*/tools/hccl_test/*/bin/mpirun'):
 report['mpi_candidates']+=__import__('glob').glob(pattern)
report['urma_devices']=[str(p) for p in Path('/dev/uburma').glob('*')] if Path('/dev/uburma').is_dir() else []
report['hccl_test_libraries']=[]
test=Path('/usr/local/Ascend/cann-9.3.0/tools/hccl_test/bin/all_reduce_test')
if test.is_file():
 d=subprocess.run(['ldd',str(test)],capture_output=True,text=True,timeout=10)
 report['hccl_test_libraries']=[s.strip() for s in d.stdout.splitlines() if 'mpi' in s.lower() or 'not found' in s.lower()][:8]
(work/'runtime-stage.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
'''
        probe = '''import importlib.metadata,importlib.util,json,pathlib,subprocess,sys
root=pathlib.Path('/work/output');wheels=list((root/'wheels').glob('*.whl'))
with (root/'install-wheel.log').open('w') as log:
 r=subprocess.run([sys.executable,'-m','pip','install','--no-index','--no-deps','--target',str(root/'python'),str(wheels[0])],stdout=log,stderr=subprocess.STDOUT,timeout=60)
assert r.returncode==0,'task-local wheel install failed'
extension=next((root/'python/deep_gemm').glob('_C*.so'))
ldd=subprocess.run(['ldd',str(extension)],capture_output=True,text=True,timeout=10)
print(json.dumps(dict(wheel_installed=True,extension=str(extension),missing_libraries=[s.strip() for s in ldd.stdout.splitlines() if 'not found' in s],tilelang_present=importlib.util.find_spec('tilelang') is not None,torch_version=importlib.metadata.version('torch'),torch_npu_version=importlib.metadata.version('torch_npu'))))
'''
        replacements = {'REMOTE_ROOT': self.remote_root, 'ARCHIVE_SHA': bundle['sha256'],
                        'WHEEL_SHA': self.args['wheel_sha256'], 'IMAGE': self.image, 'PROBE': probe}
        for key, value in replacements.items():
            code = code.replace(key, repr(value))
        reports = self.call(code, payload=body, timeout=140, label='runtime-stage-all8')
        assert len(reports) == 8
        return dict(stage='runtime-staged', bundle=bundle, hosts=reports, tests_started=False)

    def prepare_runtime(self):
        probe = '''import importlib.util,json,os,pathlib,subprocess,sys
root=pathlib.Path('/work/output');env=os.environ.copy()
libraries=[str(pathlib.Path(importlib.util.find_spec(name).origin).parent/'lib') for name in ('torch','torch_npu')]
env['LD_LIBRARY_PATH']=':'.join(libraries+['/usr/local/mpich-4.1.3/lib',env.get('LD_LIBRARY_PATH','')])
env['PYTHONPATH']=str(root/'python')
extension=next((root/'python/deep_gemm').glob('_C*.so'))
missing={}
for name,path in [('deep_gemm',extension),('hccl_test',pathlib.Path('/opt/hccl_test/bin/all_reduce_test'))]:
 result=subprocess.run(['ldd',str(path)],capture_output=True,text=True,env=env,timeout=10)
 missing[name]=[s.strip() for s in result.stdout.splitlines() if 'not found' in s]
code='import json,torch,torch_npu,deep_gemm; print(json.dumps(dict(version=deep_gemm.__version__,module=deep_gemm.__file__)))'
result=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,env=env,timeout=30)
report=dict(missing_libraries=missing,import_exit=result.returncode)
if result.returncode==0:report['import']=next(json.loads(line) for line in result.stdout.splitlines() if line.startswith('{'))
else:report['diagnostics']=[s[:350] for s in result.stderr.splitlines() if 'Error' in s or 'not found' in s][-4:]
print(json.dumps(report))
'''
        code = '''import hashlib,json,shutil,subprocess
from pathlib import Path
work=Path(REMOTE_ROOT);runtime=work/'runtime';runtime.mkdir(exist_ok=True)
raw=runtime/'rootinfo-host.json';rootinfo=runtime/'rootinfo.json'
report={'tests_started':False,'npu_devices_requested':False}
if not raw.is_file():
 command=shutil.which('mindcluster-tools');assert command
 result=subprocess.run([command,'rootinfo','--output',str(raw)],capture_output=True,text=True,timeout=35)
 (runtime/'rootinfo-generation.log').write_text(result.stdout+'\\n'+result.stderr)
 report['rootinfo_generation_exit']=result.returncode
else:report['rootinfo_generation_exit']=0;report['rootinfo_reused']=True
if raw.is_file() and report['rootinfo_generation_exit']==0:
 data=json.loads(raw.read_text());topology=Path(data['topo_file_path']);assert topology.is_file()
 target=runtime/'topology.json';shutil.copyfile(topology,target)
 data['topo_file_path']='/work/runtime/topology.json'
 rootinfo.write_text(json.dumps(data,indent=2))
 report['rootinfo_sha256']=hashlib.sha256(rootinfo.read_bytes()).hexdigest()
 report['topology_sha256']=hashlib.sha256(target.read_bytes()).hexdigest()
 report['rootinfo_ready']=True
else:report['rootinfo_ready']=False
mpi=Path('/usr/local/mpich-4.1.3');test=Path('/usr/local/Ascend/cann-9.3.0/tools/hccl_test')
assert (mpi/'bin/mpirun').is_file() and (test/'bin/all_reduce_test').is_file()
name='megamoe-runtime-check-a7'
command=['docker','run','--rm','--name',name,'--runtime=runc','--network=none','-e','ASCEND_VISIBLE_DEVICES=void','-v',str(work)+':/work','-v','/usr/local/Ascend/driver:/usr/local/Ascend/driver:ro','-v',str(mpi)+':'+str(mpi)+':ro','-v',str(test)+':/opt/hccl_test:ro',IMAGE,'bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1; export LD_LIBRARY_PATH=/work/output/compiler-runtime:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH}; exec python3 -c "$1"','bash',PROBE]
try:
 result=subprocess.run(command,capture_output=True,text=True,timeout=65)
 (runtime/'cpu-import.log').write_text(result.stdout+'\\n'+result.stderr)
 report['cpu_probe_exit']=result.returncode
 if result.returncode==0:report['cpu_probe']=json.loads(result.stdout)
 else:report['cpu_diagnostics']=[s[:300] for s in result.stderr.splitlines() if 'Error' in s][-3:]
except subprocess.TimeoutExpired:
 subprocess.run(['docker','stop','--time','5',name],capture_output=True,timeout=20);report['cpu_probe_timed_out']=True
(runtime/'prepare.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''
        for key, value in {'REMOTE_ROOT': self.remote_root, 'IMAGE': self.image, 'PROBE': probe}.items():
            code = code.replace(key, repr(value))
        reports = self.call(code, timeout=140, label='runtime-prepare-all8')
        assert len(reports) == 8
        inventory = json.loads((self.state / 'clusters.json').read_text(encoding='utf-8-sig'))
        cluster = inventory['clusters']['megamoe-pod64']
        targets = [host['address'] for host in cluster['hosts']]
        code = '''import concurrent.futures,json,subprocess
from pathlib import Path
work=Path(REMOTE_ROOT);targets=TARGETS
known=work/'runtime/mpi-known-hosts'
def check(host):
 try:
  result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=3','-o','StrictHostKeyChecking=accept-new','-o','UserKnownHostsFile='+str(known),'root@'+host,'true'],capture_output=True,timeout=6)
  return result.returncode
 except subprocess.TimeoutExpired:return None
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:codes=list(pool.map(check,targets))
mpi=Path('/usr/local/mpich-4.1.3/bin/mpiexec.hydra')
version=subprocess.run(['/usr/local/mpich-4.1.3/bin/mpirun','-version'],capture_output=True,text=True,timeout=8)
interface=subprocess.run(['ip','-j','-4','addr','show'],capture_output=True,text=True,timeout=5)
interfaces=[row['ifname'] for row in json.loads(interface.stdout) if any(info.get('local')==targets[0] for info in row.get('addr_info',[]))] if interface.returncode==0 else []
report={'interhost_ssh_exitcodes':codes,'all_interhost_ssh_ready':all(code==0 for code in codes),'master_interfaces':interfaces,'autofork_option_present':b'HYDRA_LAUNCHER_AUTOFORK' in mpi.read_bytes(),'mpich_version':[s.strip() for s in version.stdout.splitlines() if 'Version:' in s][:1],'tests_started':False}
(work/'runtime/mpi-bootstrap-readiness.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''
        for key, value in {'REMOTE_ROOT': self.remote_root, 'TARGETS': targets}.items():
            code = code.replace(key, repr(value))
        mpi = self.call(code, cluster='builder', timeout=35, label='mpi-bootstrap-readiness')
        assert len(mpi) == 1
        return dict(stage='runtime-preparation-observed', hosts=reports, mpi=mpi[0], tests_started=False)

    def check_occupancy(self):
        inventory = json.loads((self.state / 'clusters.json').read_text(encoding='utf-8-sig'))
        cluster = inventory['clusters']['megamoe-pod64']
        targets = [host['address'] for host in cluster['hosts']]
        environments = json.loads((self.state / 'env_list.json').read_text(encoding='utf-8-sig'))
        assert environments['version'] == 1 and len(environments['environments']) == 8
        devices = environments['defaults']['devices']
        assert devices == list(range(8))
        assert all(row.get('devices', devices) == devices for row in environments['environments'])
        assert {row['host'] for row in environments['environments']} == set(targets)
        code = '''import concurrent.futures,datetime,json,re,shutil,subprocess
from pathlib import Path
work=Path(REMOTE_ROOT)
binary=shutil.which('npu-smi') or '/usr/local/Ascend/driver/tools/npu-smi'
containers=[]
for name in ('megamoe-full64-979aa1f-a1','megamoe-full64-979aa1f-a2'):
 owner=subprocess.run(['docker','inspect','--format','{{.Id}} {{index .Config.Labels "cross-zone-session"}}',name],capture_output=True,text=True,timeout=8)
 identity=owner.stdout.split()
 if owner.returncode==0 and len(identity)==2 and identity[1]==SESSION:containers.append(identity[0])
def check(device):
 try:
  r=subprocess.run([binary,'info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=6)
  text=r.stdout+'\\n'+r.stderr
  state='indeterminate'
  if r.returncode==0:
   if re.search(r'Process id\\s*:',text):state='busy'
   elif re.search(r'NPU ID\\s*:\\s*'+str(device)+r'(\\s|$)',text):state='idle'
  counts={'owned_processes':0,'external_processes':0,'unknown_processes':0}
  for pid in re.findall(r'Process id\\s*:\\s*(\\d+)',text):
   try:
    group=Path('/proc')/pid/'cgroup'
    content=group.read_text()
    kind='unknown_processes' if not containers else ('owned_processes' if any(container in content for container in containers) else 'external_processes')
   except OSError:kind='unknown_processes'
   counts[kind]+=1
  return dict(device=device,state=state,query_exit=r.returncode,**counts)
 except Exception as error:return {'device':device,'state':'indeterminate','error_type':type(error).__name__}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:status=list(pool.map(check,DEVICES))
try:
 health=subprocess.run([binary,'info'],capture_output=True,text=True,timeout=8)
 (work/'runtime/npu-health.txt').write_text((health.stdout+'\\n'+health.stderr)[:262144]);health_exit=health.returncode
except Exception as error:
 (work/'runtime/npu-health.txt').write_text(type(error).__name__);health_exit=None
report={'checked_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'devices':status,'all_idle':all(row['state']=='idle' for row in status),'health_capture_exit':health_exit,'health_is_launch_gate':False}
(work/'runtime/occupancy.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''
        code = code.replace('REMOTE_ROOT', repr(self.remote_root)).replace('DEVICES', repr(devices))
        code = code.replace('SESSION', repr(self.args['session_id']))
        occupancy = self.call(code, timeout=25, label='pre-runtime-occupancy')
        assert len(occupancy) == 8
        return occupancy

    def start_runtime(self):
        inventory = json.loads((self.state / 'clusters.json').read_text(encoding='utf-8-sig'))
        cluster = inventory['clusters']['megamoe-pod64']
        targets = [host['address'] for host in cluster['hosts']]
        occupancy = self.check_occupancy()
        if not all(row['all_idle'] for row in occupancy):
            return dict(stage='waiting-for-idle', occupancy=occupancy, retry_after_seconds=60,
                        npu_workload_started=False)
        directory = Path(__file__).resolve().parent
        sources = {name: (directory / name).read_text() for name in
                   ('runtime_env.sh', 'mpi_ssh.py', 'mpi_probe.c', 'profile_full64.py', 'collect_profile.py')}
        config = dict(hosts=targets, user=cluster.get('user', 'root'),
                      container='megamoe-full64-979aa1f-a2')
        code = '''import glob,json,os,shlex,stat,subprocess
from pathlib import Path
work=Path(REMOTE_ROOT);runtime=work/'runtime';config=CONFIG
prepare=json.loads((runtime/'prepare.json').read_text())
assert prepare['rootinfo_ready'] and prepare['cpu_probe']['import_exit']==0
assert not any(prepare['cpu_probe']['missing_libraries'].values())
for name,source in SOURCES.items():
 target=runtime/name;target.write_text(source);target.chmod(0o755)
(runtime/'mpi_hosts.json').write_text(json.dumps(config))
(runtime/'hostfile').write_text(''.join(host+':8\\n' for host in config['hosts']))
r=subprocess.run(['ip','-j','-4','addr','show'],capture_output=True,text=True,check=True,timeout=5)
interfaces=[row['ifname'] for row in json.loads(r.stdout) if any(info.get('local') in config['hosts'] for info in row.get('addr_info',[]))]
assert len(interfaces)==1
(runtime/'node_env.sh').write_text('export HCCL_SOCKET_IFNAME='+shlex.quote(interfaces[0])+'\\n')
name=config['container']
query=subprocess.run(['docker','inspect','--format','{{json .Config.Labels}}',name],capture_output=True,text=True,timeout=10)
if query.returncode==0:
 labels=json.loads(query.stdout);assert labels.get('cross-zone-session')==SESSION and labels.get('purpose')=='megamoe-full64'
 running=subprocess.run(['docker','inspect','--format','{{.State.Running}}',name],capture_output=True,text=True,check=True,timeout=10)
 assert running.stdout.strip()=='true','owned container stopped; inspect before recreating'
else:
 command=['docker','run','-d','--name',name,'--runtime=runc','--network=host','--shm-size=2g','--ulimit','memlock=-1:-1','--label','cross-zone-session='+SESSION,'--label','purpose=megamoe-full64','-e','ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7','-e','LD_LIBRARY_PATH=/usr/local/mpich-4.1.3/lib:/work/output/compiler-runtime','-v',str(work)+':/work','-v','/usr/local/Ascend/driver:/usr/local/Ascend/driver:ro','-v','/usr/local/mpich-4.1.3:/usr/local/mpich-4.1.3:ro','-v','/usr/local/Ascend/cann-9.3.0/tools/hccl_test:/opt/hccl_test:ro','-v',str(runtime/'rootinfo.json')+':/etc/hccl_rootinfo.json:ro']
 candidates=['/dev/davinci'+str(device) for device in range(8)]+['/dev/davinci_manager','/dev/devmm_svm','/dev/hisi_hdc']+glob.glob('/dev/uburma/*')+glob.glob('/dev/ummu*')+glob.glob('/dev/ummu/*')+glob.glob('/dev/infiniband/*')
 for device in candidates:
  if os.path.exists(device) and stat.S_ISCHR(os.stat(device).st_mode):command+=['--device',device+':'+device]
 command += [IMAGE,'sleep','7200']
 subprocess.run(command,capture_output=True,check=True,timeout=25)
inspect_code='from pathlib import Path; print(sum(p.read_text().strip() in ("hydra_pmi_proxy","mpi_probe") for p in Path("/proc").glob("[0-9]*/comm") if p.is_file()))'
inspect=subprocess.run(['docker','exec',name,'python3','-c',inspect_code],capture_output=True,text=True,timeout=10)
assert inspect.returncode==0 and inspect.stdout.strip()=='0','old owned MPI processes need inspection before restart'
compile=subprocess.run(['docker','exec',name,'/usr/local/mpich-4.1.3/bin/mpicc','/work/runtime/mpi_probe.c','-o','/work/runtime/mpi_probe'],capture_output=True,text=True,timeout=25)
(runtime/'mpi-probe-compile.log').write_text(compile.stdout+'\\n'+compile.stderr)
report={'container':name,'container_ready':True,'mpi_probe_compile_exit':compile.returncode,'npu_workload_started':False}
if compile.returncode:report['diagnostics']=compile.stderr.splitlines()[-3:]
(runtime/'container-ready.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''
        for key, value in {'REMOTE_ROOT': self.remote_root, 'CONFIG': config, 'SOURCES': sources,
                           'SESSION': self.args['session_id'], 'IMAGE': self.image}.items():
            code = code.replace(key, repr(value))
        containers = self.call(code, timeout=80, label='runtime-containers-all8')
        assert len(containers) == 8 and all(row['mpi_probe_compile_exit'] == 0 for row in containers)
        code = '''import json,os,re,subprocess
from pathlib import Path
work=Path(REMOTE_ROOT);runtime=work/'runtime';reportfile=runtime/'mpi-probe-v2-result.json'
if reportfile.is_file():
 saved=json.loads(reportfile.read_text());assert saved['status']=='PASS','previous MPI probe needs inspection'
 print(json.dumps(dict(saved,reused=True)))
else:
 readiness=json.loads((runtime/'mpi-bootstrap-readiness.json').read_text())
 assert readiness['all_interhost_ssh_ready'] and readiness['autofork_option_present']
 reportfile.write_text(json.dumps({'status':'RUNNING'}))
 env=os.environ.copy();env['HYDRA_LAUNCHER_AUTOFORK']='0';env['LD_LIBRARY_PATH']='/usr/local/mpich-4.1.3/lib:'+env.get('LD_LIBRARY_PATH','')
 command=['/usr/local/mpich-4.1.3/bin/mpirun','-iface',readiness['master_interfaces'][0],'-launcher','ssh','-launcher-exec',str(runtime/'mpi_ssh.py'),'-f',str(runtime/'hostfile'),'-ppn','8','-n','64','-genvnone','/work/runtime/runtime_env.sh','/work/runtime/mpi_probe']
 report={'npu_workload_started':False}
 try:
  result=subprocess.run(command,capture_output=True,text=True,env=env,timeout=75)
  (runtime/'mpi-probe.log').write_text(result.stdout+'\\n'+result.stderr)
  ranks=[(int(a),int(b)) for a,b in re.findall(r'MPI_PROBE rank=(\\d+) world=(\\d+)',result.stdout)]
  report.update(exit_code=result.returncode,rank_records=len(ranks),all_64_ranks=sorted(ranks)==[(rank,64) for rank in range(64)])
  report['status']='PASS' if result.returncode==0 and report['all_64_ranks'] else 'FAIL'
  report['diagnostics']=[s[:300] for s in result.stderr.splitlines() if any(k in s.lower() for k in ('error','failed','not found','traceback','assertion'))][-4:]
 except subprocess.TimeoutExpired as error:
  (runtime/'mpi-probe.log').write_bytes((error.stdout or b'')+b'\\n'+(error.stderr or b''))
  report.update(status='TIMED_OUT',cleanup_required=True)
 reportfile.write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''.replace('REMOTE_ROOT', repr(self.remote_root))
        probe = self.call(code, cluster='builder', timeout=95, label='mpi-rank-probe')
        assert len(probe) == 1
        return dict(stage='runtime-start-observed', occupancy=occupancy, containers=containers,
                    mpi=probe[0], npu_workload_started=False)

    def wait_runtime(self):
        for index in range(5):
            next_check = time.monotonic() + 60
            result = self.repair_ummu() if self.args.get('environment_repair') == 'map-ummu' else self.start_runtime()
            if result.get('stage') != 'waiting-for-idle':
                return result
            devices = [device for host in result['occupancy'] for device in host['devices']]
            counts = {key: sum(device.get(key, 0) for device in devices) for key in
                      ('owned_processes', 'external_processes', 'unknown_processes')}
            print(json.dumps(dict(poll=index + 1, busy=sum(d['state'] == 'busy' for d in devices),
                                  idle=sum(d['state'] == 'idle' for d in devices), **counts)), flush=True)
            if counts['owned_processes']:
                result['owned_process_inspection_needed'] = True
                return result
            if index < 4:
                time.sleep(max(0, min(60, next_check - time.monotonic())))
        return result

    def qualify_hccl(self):
        occupancy = self.check_occupancy()
        if not all(row['all_idle'] for row in occupancy):
            return dict(stage='waiting-for-idle', occupancy=occupancy, retry_after_seconds=60,
                        npu_workload_started=False)
        source = (Path(__file__).resolve().parent / 'hccl_rank.py').read_text()
        code = '''import hashlib,json,subprocess
from pathlib import Path
work=Path(REMOTE_ROOT);runtime=work/'runtime';name='megamoe-full64-979aa1f-a2'
(runtime/'hccl_rank.py').write_text(SOURCE)
image=subprocess.run(['docker','inspect','--format','{{.Image}}',name],capture_output=True,text=True,check=True,timeout=8).stdout.strip()
host_config=json.loads(subprocess.run(['docker','inspect','--format','{{json .HostConfig}}',name],capture_output=True,text=True,check=True,timeout=8).stdout)
paths={'hccl_test':'/usr/local/Ascend/cann-9.3.0/tools/hccl_test/bin/all_reduce_test','mpi_library':'/usr/local/mpich-4.1.3/lib/libmpi.so.12','driver_version':'/usr/local/Ascend/driver/version.info','firmware_version':'/usr/local/Ascend/firmware/version.info','rootinfo':str(runtime/'rootinfo.json'),'topology':str(runtime/'topology.json'),'cxx_runtime':str(work/'output/compiler-runtime/libstdc++.so.6')}
stamp={'image_id':image,'devices':list(range(8)),'algorithm':'aiv_only'}
stamp['container_access']={key:host_config.get(key) for key in ('Devices','Runtime','ShmSize','IpcMode','Ulimits','CapAdd','SecurityOpt','Privileged')}
for key,value in paths.items():
 path=Path(value);stamp[key+'_sha256']=hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
assert stamp['hccl_test_sha256'] and stamp['mpi_library_sha256'] and stamp['driver_version_sha256']
(runtime/'hccl-environment.json').write_text(json.dumps(stamp,indent=2));print(json.dumps(stamp))
'''.replace('REMOTE_ROOT', repr(self.remote_root)).replace('SOURCE', repr(source))
        stamps = self.call(code, timeout=30, label='hccl-environment')
        assert len(stamps) == 8
        if self.args.get('environment_repair') == 'map-ummu':
            assert all(any(device['PathOnHost'].startswith('/dev/ummu') for device in
                           stamp['container_access']['Devices']) for stamp in stamps)
        identity = hashlib.sha256(json.dumps(stamps, sort_keys=True).encode()).hexdigest()
        reportfile = self.state / 'hccl-qualification-result.json'
        retained = [reportfile]
        for directory in (self.state, self.workspace, Path.cwd()):
            retained += list(directory.glob('*hccl*qualification*.json'))[:20]
        for path in dict.fromkeys(retained):
            if not path.is_file() or path.stat().st_size > 65536:
                continue
            saved = json.loads(path.read_text(encoding='utf-8-sig'))
            if saved.get('environment_id') == identity:
                if saved.get('status') == 'PASS':
                    return dict({key: value for key, value in saved.items()
                                 if key not in ('environment', 'per_rank')}, reused=True)
                return dict(status='BLOCKED', reason='该环境已有未通过或未完成的 HCCL 资格认证，禁止重跑',
                            environment_id=identity, retained_report=str(path))
        if reportfile.exists():
            previous = json.loads(reportfile.read_text())
            old_id = previous['environment_id']
            assert len(old_id) == 64 and all(char in '0123456789abcdef' for char in old_id)
            assert previous['status'] == 'FAIL' and old_id != identity
            assert self.args.get('environment_repair') == 'map-ummu', '未记录实质环境修复，禁止再次资格验证'
            archived = self.state / f'hccl-qualification-{old_id}.json'
            if archived.exists():
                assert archived.read_bytes() == reportfile.read_bytes()
            else:
                archived.write_bytes(reportfile.read_bytes())
        reportfile.write_text(json.dumps(dict(status='RUNNING', environment_id=identity,
            environment=stamps, algorithm='aiv_only', world_size=64, npu_launch_attempted=True), indent=2))
        code = '''import json,os,subprocess
from pathlib import Path
work=Path(REMOTE_ROOT);runtime=work/'runtime';identity=ENVIRONMENT_ID
probe=json.loads((runtime/'mpi-probe-v2-result.json').read_text());assert probe['status']=='PASS' and probe['all_64_ranks']
marker=runtime/('hccl-launch-'+identity+'.json')
assert not marker.exists(),'HCCL launch already attempted in this environment; inspect saved result'
readiness=json.loads((runtime/'mpi-bootstrap-readiness.json').read_text())
env=os.environ.copy();env['HYDRA_LAUNCHER_AUTOFORK']='0';env['LD_LIBRARY_PATH']='/usr/local/mpich-4.1.3/lib:'+env.get('LD_LIBRARY_PATH','')
command=['/usr/local/mpich-4.1.3/bin/mpirun','-iface',readiness['master_interfaces'][0],'-launcher','ssh','-launcher-exec',str(runtime/'mpi_ssh.py'),'-f',str(runtime/'hostfile'),'-ppn','8','-n','64','-genvnone','/work/runtime/runtime_env.sh','python3','/work/runtime/hccl_rank.py','--environment-id',identity]
report={'status':'RUNNING','command':command,'npu_launch_attempted':True}
marker.write_text(json.dumps(report,indent=2))
log=runtime/('hccl-launch-'+identity+'.log')
try:
 with log.open('w') as stream:result=subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT,env=env,timeout=450)
 report.update(status='EXITED',exit_code=result.returncode)
except subprocess.TimeoutExpired:report.update(status='TIMED_OUT',exit_code=None,cleanup_required=True)
marker.write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''.replace('REMOTE_ROOT', repr(self.remote_root)).replace('ENVIRONMENT_ID', repr(identity))
        launches = self.call(code, cluster='builder', timeout=480, label='hccl-launch')
        assert len(launches) == 1
        code = '''import json
from pathlib import Path
directory=Path(REMOTE_ROOT)/'runtime/hccl-qualifications'/ENVIRONMENT_ID
rows=[json.loads(path.read_text()) for path in sorted(directory.glob('rank*.json'))]
print(json.dumps({'ranks':rows}))
'''.replace('REMOTE_ROOT', repr(self.remote_root)).replace('ENVIRONMENT_ID', repr(identity))
        hosts = self.call(code, timeout=20, label='hccl-rank-results')
        rows = [row for host in hosts for row in host['ranks']]
        all_ranks = sorted(row['rank'] for row in rows) == list(range(64))
        exits_ok = all_ranks and all(row.get('exit_code') == 0 for row in rows)
        explicit_failure = any(row.get('explicit_hccl_failure', False) for row in rows)
        success_rows = sum(len(row.get('correctness_success_lines', [])) for row in rows)
        passed = launches[0].get('exit_code') == 0 and exits_ok and success_rows > 0 and not explicit_failure
        result = dict(status='PASS' if passed else 'FAIL', environment_id=identity, environment=stamps,
            environment_repair=self.args.get('environment_repair'),
            algorithm='aiv_only', world_size=64, rank_records=len(rows), all_ranks_present=all_ranks,
            zero_exit_ranks=sum(row.get('exit_code') == 0 for row in rows),
            correctness_success_rows=success_rows, explicit_hccl_failure=explicit_failure,
            launch=launches[0], npu_launch_attempted=True, per_rank=rows)
        reportfile.write_text(json.dumps(result, indent=2))
        summary = {key: value for key, value in result.items() if key not in ('environment', 'per_rank')}
        summary['report'] = str(reportfile)
        summary['first_failed_rank'] = next((row for row in rows if row.get('exit_code') != 0 or
                                              row.get('explicit_hccl_failure')), None)
        return summary

    def repair_ummu(self):
        assert self.args.get('environment_repair') == 'map-ummu'
        code = '''import glob,json,stat
from pathlib import Path
paths=[]
for candidate in glob.glob('/dev/ummu*')+glob.glob('/dev/ummu/*'):
 path=Path(candidate)
 if path.exists() and stat.S_ISCHR(path.stat().st_mode):paths.append(candidate)
print(json.dumps({'ummu_devices':sorted(set(paths))}))
'''
        devices = self.call(code, timeout=15, label='ummu-host-devices')
        assert len(devices) == 8 and all(row['ummu_devices'] for row in devices), '有主机缺少 UMMU 控制节点'
        code = '''import json,subprocess
from pathlib import Path
name='megamoe-full64-979aa1f-a1';work=Path(REMOTE_ROOT)
result=subprocess.run(['docker','inspect','--format','{{json .Config.Labels}}',name],capture_output=True,text=True,timeout=8)
assert result.returncode==0 and json.loads(result.stdout).get('cross-zone-session')==SESSION
state=subprocess.run(['docker','inspect','--format','{{.State.Running}}',name],capture_output=True,text=True,check=True,timeout=8).stdout.strip()
if state=='true':subprocess.run(['docker','stop','--time','5',name],capture_output=True,check=True,timeout=20)
report={'old_container':name,'old_container_stopped':True,'preserved_logs':str(work/'runtime/hccl-qualification'),'repair':'add UMMU device mapping to replacement task containers'}
(work/'runtime/ummu-repair.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''.replace('REMOTE_ROOT', repr(self.remote_root)).replace('SESSION', repr(self.args['session_id']))
        stopped = self.call(code, timeout=35, label='stop-old-owned-containers')
        assert len(stopped) == 8
        result = self.start_runtime()
        if result['stage'] == 'waiting-for-idle':
            return result
        assert result['mpi']['status'] == 'PASS'
        result = self.qualify_hccl()
        result['environment_repair'] = 'map-ummu'
        return result

    def run_full(self, phase):
        assert phase in ('correctness', 'performance')
        qualification = json.loads((self.state / 'hccl-qualification-result.json').read_text())
        assert qualification['status'] == 'PASS', 'HCCL 资格认证未通过，停止算子测试'
        summary_file = self.state / f'full-{phase}-summary.json'
        if summary_file.exists():
            saved = json.loads(summary_file.read_text())
            assert saved['status'] == 'PASS', '上次尝试需检查保存证据，禁止重复启动'
            return dict(saved, reused=True)
        if phase == 'performance':
            previous = json.loads((self.state / 'full-correctness-summary.json').read_text())
            assert previous['status'] == 'PASS' and previous['passed_ranks'] == 64
        occupancy = self.check_occupancy()
        if not all(row['all_idle'] for row in occupancy):
            return dict(stage='waiting-for-idle', occupancy=occupancy, retry_after_seconds=60,
                        npu_workload_started=False)
        inventory = json.loads((self.state / 'clusters.json').read_text(encoding='utf-8-sig'))
        targets = [host['address'] for host in inventory['clusters']['megamoe-pod64']['hosts']]
        source_directory = Path(__file__).resolve().parent
        sources = {name: (source_directory / name).read_text() for name in
                   ('test_node.py', 'profile_full64.py', 'collect_profile.py')}
        code = '''import hashlib,json
from pathlib import Path
work=Path(REMOTE_ROOT)
identities={}
for name,source in SOURCES.items():
 path=work/'runtime'/name;path.write_text(source);identities[name]=hashlib.sha256(path.read_bytes()).hexdigest()
print(json.dumps({'scripts':identities}))
'''.replace('REMOTE_ROOT', repr(self.remote_root)).replace('SOURCES', repr(sources))
        installed = self.call(code, timeout=20, label=f'{phase}-scripts')
        assert len(installed) == 8 and all(row == installed[0] for row in installed)
        code = '''import json,os,socket,subprocess
from pathlib import Path
work=Path(REMOTE_ROOT);runtime=work/'runtime';phase=PHASE;targets=TARGETS
assert not (runtime/('full-'+phase+'-launch.json')).exists(),'launch already attempted; inspect saved result'
ports=None
for first in range(25300,25400,2):
 sockets=[]
 try:
  for port in (first,first+1,first+41,first+7421):
   sock=socket.socket();sockets.append(sock);sock.bind((targets[0],port))
  ports=(first,first+1);break
 except OSError:pass
 finally:
  for sock in sockets:sock.close()
assert ports is not None,'no free rendezvous ports in task range'
(runtime/'node-hostfile').write_text(''.join(host+':1\\n' for host in targets))
readiness=json.loads((runtime/'mpi-bootstrap-readiness.json').read_text())
env=os.environ.copy();env['HYDRA_LAUNCHER_AUTOFORK']='0';env['LD_LIBRARY_PATH']='/usr/local/mpich-4.1.3/lib:'+env.get('LD_LIBRARY_PATH','')
command=['/usr/local/mpich-4.1.3/bin/mpirun','-iface',readiness['master_interfaces'][0],'-launcher','ssh','-launcher-exec',str(runtime/'mpi_ssh.py'),'-f',str(runtime/'node-hostfile'),'-ppn','1','-n','8','-genvnone','/work/runtime/runtime_env.sh','python3','/work/runtime/test_node.py',phase,'--master',targets[0],'--port',str(ports[0]),'--tilexr-port',str(ports[1])]
report={'status':'RUNNING','phase':phase,'master_port':ports[0],'tilexr_port':ports[1],'command':command,'npu_launch_attempted':True}
marker=runtime/('full-'+phase+'-launch.json');marker.write_text(json.dumps(report,indent=2))
log=runtime/('full-'+phase+'-launch.log')
try:
 with log.open('w') as stream:result=subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT,env=env,timeout=600)
 report.update(status='EXITED',exit_code=result.returncode)
except subprocess.TimeoutExpired:report.update(status='TIMED_OUT',exit_code=None,cleanup_required=True)
marker.write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''
        for key, value in {'REMOTE_ROOT': self.remote_root, 'PHASE': phase, 'TARGETS': targets}.items():
            code = code.replace(key, repr(value))
        summary_file.write_text(json.dumps(dict(status='RUNNING', phase=phase, npu_launch_attempted=True)))
        launches = self.call(code, cluster='builder', timeout=630, label=f'full-{phase}-launch')
        assert len(launches) == 1
        result = dict(status='FAIL', phase=phase, launch=launches[0],
            qualification_environment_id=qualification['environment_id'],
            hidden=5120, intermediate_hidden=2304, batch_size=1024, topk=6,
            experts=384, shared_experts=1, ep=64, op_mode='full', routing='balanced',
            deepgemm_revision='979aa1f51663b56ead489d59e2debe163c9c0515',
            tilexr_revision='365cb557d05ffa9d94e5d04b41596d08a3df0385',
            source_patches=json.loads((self.state / 'capacity-deployment-result.json').read_text())['source_patches'],
            script_hashes=installed[0]['scripts'], npu_launch_attempted=True)
        if phase == 'correctness':
            code = '''import json
from pathlib import Path
root=Path(REMOTE_ROOT)/'output/correctness'
rows=[]
for path in sorted(root.glob('rank*_tilexr_dispatch.json')):rows.extend(json.loads(path.read_text()))
print(json.dumps({'records':rows}))
'''.replace('REMOTE_ROOT', repr(self.remote_root))
            hosts = self.call(code, timeout=20, label='full-correctness-records')
            rows = [row for host in hosts for row in host['records']]
            expected = dict(world_size=64, tokens_per_rank=1024, op_mode='full', rounds=3,
                dispatch='tilexr-udma-write', combine='tilexr-urma-v0', mte_combine_reference='PASS',
                finite_output='PASS', repeated_output='PASS', expert_counts='PASS', cleanup_completed=True)
            passed = [row for row in rows if all(row.get(key) == value for key, value in expected.items())]
            all_ranks = sorted(row['rank'] for row in passed) == list(range(64))
            result.update(passed_ranks=len(passed), rank_records=len(rows), all_ranks_present=all_ranks,
                correctness_basis='三轮输入复用；MTE Combine逐元素一致；有限输出；专家计数和远端发送行数',
                status='PASS' if all_ranks and launches[0].get('exit_code') == 0 else 'FAIL')
            (self.state / 'full-correctness-ranks.json').write_text(json.dumps(rows, indent=2))
        else:
            result.update(status='CAPTURED' if launches[0].get('exit_code') == 0 else 'FAIL',
                          statistics_status='NOT_COLLECTED')
        summary_file.write_text(json.dumps(result, indent=2))
        return result

    def collect_performance(self):
        summary_file = self.state / 'full-performance-summary.json'
        capture = json.loads(summary_file.read_text())
        assert capture['status'] in ('CAPTURED', 'PASS') and capture['launch']['exit_code'] == 0
        if capture['status'] == 'PASS':
            return dict(capture['statistics'], reused=True)
        code = '''import base64,hashlib,io,json,tarfile,time
from pathlib import Path
root=Path(REMOTE_ROOT)/'output/performance'
deadline=time.monotonic()+45
while True:
 ranks=sorted(root.glob('rank[0-9][0-9][0-9][0-9]'))
 ready=len(ranks)==8 and all((rank/'capture.json').is_file() and len(list(rank.rglob('kernel_details.csv')))==1 for rank in ranks)
 if ready or time.monotonic()>deadline:break
 time.sleep(1)
assert ready,'profiler output incomplete or kernel_details.csv not unique'
buffer=io.BytesIO()
with tarfile.open(fileobj=buffer,mode='w:gz') as archive:
 for rank in ranks:
  csv=next(rank.rglob('kernel_details.csv'))
  for name,path in [('capture.json',rank/'capture.json'),('kernel_details.csv',csv)]:
   body=path.read_bytes();info=tarfile.TarInfo(rank.name+'/'+name);info.size=len(body);archive.addfile(info,io.BytesIO(body))
  manifest=json.dumps(dict(source_csv=str(csv),csv_sha256=hashlib.sha256(csv.read_bytes()).hexdigest())).encode()
  info=tarfile.TarInfo(rank.name+'/export_manifest.json');info.size=len(manifest);archive.addfile(info,io.BytesIO(manifest))
body=buffer.getvalue();print(json.dumps(dict(payload=base64.b64encode(body).decode(),sha256=hashlib.sha256(body).hexdigest(),ranks=len(ranks))))
'''.replace('REMOTE_ROOT', repr(self.remote_root))
        destination = self.state / 'performance-raw'
        if self.args.get('use_saved_profile_exports'):
            for rank in range(64):
                directory = destination / f'rank{rank:04d}'
                manifest = json.loads((directory / 'export_manifest.json').read_text())
                assert hashlib.sha256((directory / 'kernel_details.csv').read_bytes()).hexdigest() == manifest['csv_sha256']
                assert (directory / 'capture.json').is_file()
        else:
            exports = self.call(code, timeout=65, label='performance-raw-exports')
            assert len(exports) == 8
            destination = self.state / 'performance-raw'
            destination.mkdir(exist_ok=True)
            for export in exports:
                body = base64.b64decode(export['payload'])
                assert hashlib.sha256(body).hexdigest() == export['sha256']
                with tarfile.open(fileobj=io.BytesIO(body), mode='r:gz') as archive:
                    for member in archive:
                        parts = member.name.split('/')
                        assert member.isfile() and len(parts) == 2 and len(parts[0]) == 8
                        assert parts[0].startswith('rank') and parts[0][4:].isdigit()
                        assert parts[1] in ('capture.json', 'kernel_details.csv', 'export_manifest.json')
                        path = destination.joinpath(*parts)
                        path.parent.mkdir(exist_ok=True)
                        content = archive.extractfile(member).read()
                        if path.exists():
                            assert path.read_bytes() == content, '同一 rank 存在不同导出结果'
                        else:
                            path.write_bytes(content)
        path = Path(__file__).resolve().parent / 'collect_profile.py'
        spec = importlib.util.spec_from_file_location('megamoe_statistics', path)
        collector = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(collector)
        result = collector.collect(destination)
        reports = self.workspace / 'megamoe-full64-report'
        reports.mkdir(exist_ok=True)
        (reports / 'kernel_details.json').write_text(json.dumps(result, indent=2))
        (reports / 'environment_qualification.json').write_bytes((self.state / 'hccl-qualification-result.json').read_bytes())
        (reports / 'device_inventory.json').write_bytes((self.state / 'env_list.json').read_bytes())
        import csv
        fields = ['mean', 'median', 'min', 'max', 'p95', 'standard_deviation', 'coefficient_of_variation']
        with (reports / 'per_rank.csv').open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['kernel_name', 'task_type', 'task_type_source', 'rank', 'host_index', 'device', 'retained_samples',
                             *[field + '_us' if field != 'coefficient_of_variation' else field for field in fields]])
            for group in result['kernel_details']:
                for rank in group['per_rank']:
                    writer.writerow([group['kernel_name'], group['task_type'], group['task_type_source'], rank['rank'], rank['host_index'], rank['device'], 25,
                                     *[rank['duration_us'][field] for field in fields]])
        with (reports / 'per_iteration.csv').open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream)
            columns = ['call_index', 'min_us', 'max_us', 'median_us', 'range_us', 'fastest_rank', 'slowest_rank']
            writer.writerow(['kernel_name', 'task_type', *columns])
            for group in result['kernel_details']:
                for row in group['per_iteration']:
                    writer.writerow([group['kernel_name'], group['task_type'], *[row[key] for key in columns]])
        summary = dict(status='PASS', phase='performance', ranks=64, submitted_per_rank=30,
            retained_per_rank=25, padding_calls=20, kernel_details=[], report_directory=str(reports),
            end_to_end_latency=None, aiv_metadata_time=None, raw_record_directory=str(destination))
        for group in result['kernel_details']:
            summary['kernel_details'].append({key: group[key] for key in
                ('kernel_name', 'task_type', 'task_type_source', 'pooled_duration_us', 'pooled_wait_us',
                 'rank_mean_duration_us', 'slowest_rank_duration_us',
                 'fastest_mean_rank', 'slowest_mean_rank', 'fastest_mean_duration_us', 'slowest_mean_duration_us')})
        capture.update(status='PASS', statistics=summary)
        (reports / 'test_identity.json').write_text(json.dumps(capture, indent=2))
        summary_file.write_text(json.dumps(capture, indent=2))
        return summary

    def finish_tests(self):
        polls_left = self.args.get('idle_polls', 5)
        for phase in ('correctness', 'performance'):
            while True:
                path = self.state / f'full-{phase}-summary.json'
                if phase == 'performance' and path.exists():
                    saved = json.loads(path.read_text())
                    if saved['status'] == 'CAPTURED':
                        break
                next_check = time.monotonic() + 60
                result = self.run_full(phase)
                if result.get('stage') == 'waiting-for-idle':
                    polls_left -= 1
                    result['next_phase'] = phase
                    if polls_left == 0:
                        return result
                    print(json.dumps(dict(waiting_for_idle=True, next_phase=phase)), flush=True)
                    time.sleep(max(0, min(60, next_check - time.monotonic())))
                    continue
                if result['status'] not in ('PASS', 'CAPTURED'):
                    return result
                break
        result = self.collect_performance()
        code = '''import json,subprocess
name='megamoe-full64-979aa1f-a2'
labels=json.loads(subprocess.run(['docker','inspect','--format','{{json .Config.Labels}}',name],capture_output=True,text=True,check=True,timeout=8).stdout)
assert labels.get('cross-zone-session')==SESSION and labels.get('purpose')=='megamoe-full64'
subprocess.run(['docker','stop','--time','5',name],capture_output=True,check=True,timeout=20)
running=subprocess.run(['docker','inspect','--format','{{.State.Running}}',name],capture_output=True,text=True,check=True,timeout=8).stdout.strip()
assert running=='false'
print(json.dumps({'owned_container_stopped':True,'artifacts_preserved':True}))
'''.replace('SESSION', repr(self.args['session_id']))
        cleanup = self.call(code, timeout=40, label='stop-completed-owned-containers')
        assert len(cleanup) == 8
        result['stopped_owned_containers'] = 8
        return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    options = parser.parse_args()
    args = json.loads(options.args_file.read_text(encoding='utf-8-sig'))
    operation = Operations(args)
    try:
        phases = {'stage-runtime': operation.stage_runtime, 'prepare-runtime': operation.prepare_runtime,
                  'start-runtime': operation.start_runtime, 'wait-runtime': operation.wait_runtime,
                  'qualify-hccl': operation.qualify_hccl,
                  'repair-ummu': operation.repair_ummu,
                  'full-correctness': lambda: operation.run_full('correctness'),
                  'full-performance': lambda: operation.run_full('performance'),
                  'collect-performance': operation.collect_performance,
                  'finish-tests': operation.finish_tests}
        result = phases[args['phase']]()
        (operation.state / f"{args['phase']}-result.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result))
        if result.get('status') in ('FAIL', 'BLOCKED', 'TIMED_OUT'):
            raise SystemExit(1)
    except Exception as error:
        result = dict(phase=args['phase'], error_type=type(error).__name__, diagnostic=str(error)[:200])
        (operation.state / f"{args['phase']}-result.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
