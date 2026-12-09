#!/usr/bin/env python3
# 功能：经既有 tssh 入口分发本任务产物，检查 CPU 侧依赖；不启动 NPU 测试。
# 参数来自 Bridge 的 args.json；详细输出仅保存在绿区任务目录。
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile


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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    options = parser.parse_args()
    args = json.loads(options.args_file.read_text(encoding='utf-8-sig'))
    operation = Operations(args)
    try:
        phases = {'stage-runtime': operation.stage_runtime, 'prepare-runtime': operation.prepare_runtime}
        result = phases[args['phase']]()
        (operation.state / f"{args['phase']}-result.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result))
    except Exception as error:
        result = dict(phase=args['phase'], error_type=type(error).__name__, diagnostic=str(error)[:200])
        (operation.state / 'runtime-stage-result.json').write_text(json.dumps(result, indent=2))
        print(json.dumps(result))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
