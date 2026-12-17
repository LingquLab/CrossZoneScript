"""Prepare real DeepJIT disk entries on CPU, distribute them, then resume the fixed goal."""
import argparse,hashlib,json,re,shlex,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from control import Control,HOSTS,ROOT,RUNC,save,was_killed

LEGACY='/tmp/codex-pr3-fw1-d7a9c0e-ep64-bs256-t1-20261216'
KEY1='3e09fb1cf9012989acba0428c1b9c258'
SOURCE0='131ec158b4f9b97cb0b811d4dd55e5e37547a9dbfe41faf5c05b0be6d7616097'
SOURCE1='6408300bad36863c70326c324cef2330fee42f558994d044747a19fd5ff35282'

SETUP=r'''
import hashlib,json,struct,subprocess,sys
from pathlib import Path
r=Path(ROOT_PATH);bundle=json.loads(sys.stdin.buffer.read());build=r/'build/offline-jit';build.mkdir(exist_ok=True)
for name,expected in bundle['sdk_headers'].items():
 p=r/'candidate/third-party/deep-jit/include/deep_jit'/name
 assert hashlib.sha256(p.read_bytes()).hexdigest()==expected,('SDK implementation differs',name)
entry=Path('/tmp/pr3-recvbench-20261217-pr1-chunk-r1/jit/candidate/cache/mega_moe_dispatch_urma.3e09fb1cf9012989acba0428c1b9c258')
source=(entry/'kernel.asc').read_bytes();assert hashlib.sha256(source).hexdigest()==SOURCE1
assert (entry/'.committed').is_file()
metadata=json.loads((entry/'meta.json').read_text());assert metadata['compiler_options']['arch']==3510
assert not metadata['compiler_options']['debug_info'] and not metadata['compiler_options']['dump_asm']
source0=b''.join(line for line in source.splitlines(keepends=True) if not line.startswith((b'#define DEEP_GEMM_COMBINE_TILEXR ',b'#define DEEP_GEMM_COMBINE_URMA_PORT_MODE ')))
assert hashlib.sha256(source0).hexdigest()==SOURCE0
for name,raw in [('source-mte.asc',source0),('offline-cache.cpp',bundle['cpp'].encode())]:
 p=build/name
 if p.exists():assert p.read_bytes()==raw
 else:p.write_bytes(raw)
host_command=json.loads(Path('/tmp/pr3-recvbench-20261217-pr1-r3/build/host-command.json').read_text())
host_includes=[s for s in host_command if s.startswith('-I') and ('/site-packages/' in s or '/include/python3.' in s)]
assert any('torch_npu/include' in s for s in host_includes) and any('torch/include' in s for s in host_includes)
raw=Path(sys.executable).resolve().read_bytes();assert raw[:6]==b'\x7fELF\x02\x01'
offset=struct.unpack_from('<Q',raw,32)[0];size,count=struct.unpack_from('<HH',raw,54);loader=None
for i in range(count):
 p=offset+i*size
 if struct.unpack_from('<I',raw,p)[0]==3:
  start=struct.unpack_from('<Q',raw,p+8)[0];length=struct.unpack_from('<Q',raw,p+32)[0]
  loader=raw[start:start+length].split(bytes([0]))[0].decode()
assert loader and Path(loader).is_file()
compiler='/usr/local/Ascend/cann-9.2.1/tools/hcc/bin/aarch64-target-linux-gnu-g++'
query=subprocess.run([compiler,'-print-file-name=libstdc++.so'],capture_output=True,text=True,timeout=20)
runtime=Path(query.stdout.strip());assert query.returncode==0 and runtime.is_file()
print(json.dumps(dict(status='PASS',signature=metadata['config']['extra_signature'],source1=str(entry/'kernel.asc'),source0=str(build/'source-mte.asc'),host_includes=host_includes,dynamic_linker=loader,compiler_runtime_dir=str(runtime.resolve().parent))))
'''.replace('ROOT_PATH',repr(ROOT)).replace('SOURCE1',repr(SOURCE1)).replace('SOURCE0',repr(SOURCE0))

LIVE=r'''
import json
from pathlib import Path
r=Path(ROOT_PATH);owned=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:a=[x.decode(errors='replace') for x in (p/'cmdline').read_bytes().split(bytes([0])) if x]
 except OSError:continue
 if a and Path(a[0]).name in ('bisheng','ld.lld','aarch64-target-linux-gnu-g++','cc1plus') and any(x.startswith(str(r/'build')+'/') or x.startswith(str(r/'jit')+'/') for x in a):owned.append(int(p.name))
 if a and Path(a[0]).name.startswith('offline-cache-') and a[0].startswith(str(r/'build/offline-jit')+'/'):owned.append(int(p.name))
print(json.dumps(dict(owned=owned)))
'''.replace('ROOT_PATH',repr(ROOT))

def pause(control,status,seconds):
 end=min(time.time()+seconds,control.goal['deadline_epoch'])
 while time.time()<end:
  save(control.directory/'status.json',dict(status=status,next_eligible_utc=end,deadline_epoch=control.goal['deadline_epoch']))
  time.sleep(max(0,min(60,end-time.time())))

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 assert json.loads(p.parse_args().args_file.read_text())=={}
 control=Control();state=control.directory;here=Path(__file__).parent
 for task in ('gpc-run6','gpc-arch1'):
  prior=json.loads((Path.cwd()/'runs'/task/'1/execution/execution.json').read_text())
  assert prior['status']=='EXITED' and prior['exit_code']==0
 assert not (state/'attempt-001-started.json').exists(),'Inspect existing test effects before preparation'
 control.owned_processes(label='offline-cache-prepare-owned')
 payload=json.dumps(dict(cpp=(here/'offline_cache.cpp').read_text(),sdk_headers=json.loads((here/'offline-sdk-hashes.json').read_text()))).encode()
 trial=0;prepared=None
 while time.time()<control.goal['deadline_epoch']:
  save(state/'status.json',dict(status='CPU_JIT_PREPARATION',phase='exit-check',trial=trial,deadline_epoch=control.goal['deadline_epoch']))
  check=control.call('ep64-63',RUNC+shlex.quote(LIVE),label=f'precache3-{trial:03d}-owned',timeout=30)
  if check['ssh_exit']!=0 or not check.get('result') or check['result']['owned']:
   pause(control,'WAITING_FOR_CPU_PREPARE_EXIT',60);continue
  trial+=1
  save(state/'status.json',dict(status='CPU_JIT_PREPARATION',phase='setup',trial=trial,deadline_epoch=control.goal['deadline_epoch']))
  setup=control.call('ep64-63',RUNC+shlex.quote(SETUP),payload=payload,label=f'precache3-{trial:03d}-setup',timeout=90)
  assert setup['ssh_exit']==0 and setup.get('result') and setup['result']['status']=='PASS',dict(phase='offline-cache-setup',result=setup)
  host_binary=ROOT+f'/build/offline-jit/offline-cache-v3-{trial:03d}'
  compiler='/usr/local/Ascend/cann-9.2.1/tools/hcc/bin/aarch64-target-linux-gnu-g++'
  compile_args=[compiler,'-std=c++20','-O1','-g0','-DDJ_DISABLE_GIL=1','-I'+ROOT+'/candidate/third-party/deep-jit/include','-I/usr/local/Ascend/cann-9.2.1/include',*setup['result']['host_includes'],ROOT+'/build/offline-jit/offline-cache.cpp','-o',host_binary,'-Wl,--dynamic-linker='+setup['result']['dynamic_linker'],'-Wl,-rpath,'+setup['result']['compiler_runtime_dir'],'-ldl','-pthread']
  run_args=[host_binary,ROOT+'/candidate/deep_gemm',setup['result']['source1'],setup['result']['source0'],KEY1,setup['result']['signature'],ROOT+'/jit/candidate',LEGACY+'/TileXR/include','/tmp/pr3-recvbench-20261217-pr1-chunk-r1/candidate/deep_gemm']
  failed=None
  for phase,arguments in [('host-build',compile_args),('device-cache-build',run_args)]:
   save(state/'status.json',dict(status='CPU_JIT_PREPARATION',phase=phase,trial=trial,deadline_epoch=control.goal['deadline_epoch']))
   remaining=control.goal['deadline_epoch']-time.time()
   if remaining<=0:break
   argv=['runc','--root','/run/pr3-portable-state','exec','deepep-tilexr-pr3','timeout','--signal=TERM','--kill-after=10',str(max(1,int(min(600,remaining)))),'bash','-c','source "$1";shift;export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.1;exec "$@"','offline-cache',LEGACY+'/env.sh',*arguments]
   row=control.call('ep64-63',shlex.join(argv),label=f'precache3-{trial:03d}-{phase}',timeout=max(1,min(645,remaining+30)))
   save(state/f'precache3-{trial:03d}-{phase}-result.json',row)
   if row['ssh_exit']!=0:
    failed=row;break
   if phase=='device-cache-build':
    assert row.get('result') and row['result']['status']=='PASS',dict(phase='cache-build-result',row=row)
    prepared=row['result']
  if prepared:break
  if failed and was_killed(failed):
   while time.time()<control.goal['deadline_epoch']:
    owned=control.call('ep64-63',RUNC+shlex.quote(LIVE),label=f'precache3-{trial:03d}-exit-proof',timeout=30)
    if owned['ssh_exit']==0 and owned.get('result') and not owned['result']['owned']:break
    pause(control,'WAITING_FOR_CPU_PREPARE_EXIT',60)
   pause(control,'CPU_PREPARE_KILLED_COOLDOWN',900);continue
  raise RuntimeError(json.dumps(dict(phase='offline-cache-prepare',result=failed)))
 if not prepared:
  print(json.dumps(dict(status='GOAL_EXPIRED',new_test_launches_disabled=True)));return
 entries=prepared['entries'];assert len(entries)==2 and prepared['existing_key_verified']==KEY1
 keys=[row['key'] for row in entries];assert len(set(keys))==2 and all(re.fullmatch('[0-9a-f]{32}',key) for key in keys)
 pack=r"""
import hashlib,json,sys,tarfile
from pathlib import Path
r=Path(ROOT_PATH);keys=KEYS;records=[]
p=r/'build/offline-jit/cache-both.tar.gz'
with tarfile.open(p,'w:gz') as t:
 for key in keys:
  entry=r/'jit/candidate/cache'/('mega_moe_dispatch_urma.'+key)
  assert (entry/'.committed').is_file() and (entry/'kernel.o').read_bytes().startswith(b'\x7fELF')
  records.append(dict(key=key,source_sha256=hashlib.sha256((entry/'kernel.asc').read_bytes()).hexdigest(),binary_sha256=hashlib.sha256((entry/'kernel.o').read_bytes()).hexdigest()))
  for f in sorted(entry.iterdir()):
   assert f.is_file() and not f.is_symlink();t.add(f,arcname=entry.name+'/'+f.name,recursive=False)
(r/'build/offline-jit/cache-records.json').write_text(json.dumps(records))
sys.stdout.buffer.write(p.read_bytes())
""".replace('ROOT_PATH',repr(ROOT)).replace('KEYS',repr(keys))
 packed=control.call('ep64-63',RUNC+shlex.quote(pack),label='precache-pack',timeout=90);assert packed['ssh_exit']==0
 raw=(state/'precache-pack-ep64-63.stdout').read_bytes();assert 0<len(raw)<4*1024*1024
 archive_sha=hashlib.sha256(raw).hexdigest()
 save(state/'status.json',dict(status='CPU_JIT_PREPARATION',phase='distribute',deadline_epoch=control.goal['deadline_epoch']))
 deploy=r"""
import hashlib,io,json,tarfile,sys
from pathlib import Path
r=Path(ROOT_PATH);raw=sys.stdin.buffer.read();assert hashlib.sha256(raw).hexdigest()==ARCHIVE_SHA
cache=r/'jit/candidate/cache';cache.mkdir(parents=True,exist_ok=True)
with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as t:
 for m in t.getmembers():
  path=Path(m.name);assert m.isfile() and len(path.parts)==2 and path.parts[0] in ENTRIES and path.name not in ('.','..')
  p=cache/path;p.parent.mkdir(exist_ok=True);data=t.extractfile(m).read()
  if p.exists():assert p.read_bytes()==data,('Cache file differs',m.name)
  else:p.write_bytes(data)
rows=[]
for key,expected_source in zip(KEYS,[SOURCE1,SOURCE0]):
 entry=cache/('mega_moe_dispatch_urma.'+key);assert (entry/'.committed').is_file()
 assert hashlib.sha256((entry/'kernel.asc').read_bytes()).hexdigest()==expected_source
 data=(entry/'kernel.o').read_bytes();assert data.startswith(b'\x7fELF') and len(data)>1024
 rows.append(dict(key=key,binary_sha256=hashlib.sha256(data).hexdigest(),bytes=len(data)))
identity=json.loads((r/'build/result.json').read_text());assert identity['commit']==COMMIT
include=r/'candidate/deep_gemm/include';h=hashlib.sha256()
for p in sorted(include.rglob('*.hpp')):h.update(p.relative_to(include).as_posix().encode()+bytes([0]));h.update(p.read_bytes())
assert h.hexdigest()==HEADER
print(json.dumps(dict(status='PASS',entries=rows,both_runtime_jit_entries_ready=True,npu_workload_started=False)))
""".replace('ROOT_PATH',repr(ROOT)).replace('ARCHIVE_SHA',repr(archive_sha)).replace('ENTRIES',repr(['mega_moe_dispatch_urma.'+key for key in keys])).replace('KEYS',repr(keys)).replace('SOURCE0',repr(SOURCE0)).replace('SOURCE1',repr(SOURCE1)).replace('COMMIT',repr(control.goal['commit'])).replace('HEADER',repr(control.goal['headers_sha256']))
 with ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(lambda host:control.call(host,RUNC+shlex.quote(deploy),payload=raw,label='precache-distribute',timeout=120),HOSTS))
 assert all(row['ssh_exit']==0 and row.get('result') and row['result']['both_runtime_jit_entries_ready'] for row in rows),rows
 signatures={json.dumps(row['result']['entries'],sort_keys=True) for row in rows};assert len(signatures)==1
 report=dict(status='PASS',phase='actual-jit-preparation',prepared=prepared,hosts=rows,archive_sha256=archive_sha,npu_workload_started=False)
 save(state/'cache-preparation-result.json',report);print(json.dumps(report),flush=True)

if __name__=='__main__':main()
