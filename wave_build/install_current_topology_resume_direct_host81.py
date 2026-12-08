"""Install the current, revalidated topology and resume the failed Direct case."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import ctypes,hashlib,json,os,tempfile,time
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-sparse-f2d2240-host81-bs128-v1')
saved=Path('/root/deepep-build-validation/ep16-wave-sparse-f2d2240-host81-bs128-v1/rootinfo-current-candidate.json')
data=saved.read_bytes();digest=hashlib.sha256(data).hexdigest()
assert digest=='e0980e77ccfd38c36443b623d70414eb11808a3ccaa4218a715f9953ca2b12ff'
sdk=Path('/root/deepep-build-validation/ep16-compact11-sdk-4e32ddc-host81-v1/project/third-party/shmem/install/shmem')
utils=ctypes.CDLL(str(sdk/'lib/libshmem_utils.so'),mode=ctypes.RTLD_GLOBAL)
lib=ctypes.CDLL(str(sdk/'lib/libshmem.so'),mode=ctypes.RTLD_GLOBAL)
api=lib.topo_addr_info_get_all;api.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_size_t)];api.restype=ctypes.c_int
buf=ctypes.create_string_buffer(1024*1024);size=ctypes.c_size_t(len(buf))
assert api(buf,ctypes.byref(size))==0
fresh=buf.raw[:size.value].rstrip(b'\0');parsed=json.loads(fresh);prior=json.loads(data)
assert parsed==prior, 'Current topology changed since collection; do not install stale addresses'
assert int(parsed['rank_count'])==16
assert sorted(int(r['device_id']) for r in parsed['rank_list'])==list(range(16))
assert Path(parsed['topo_file_path']).is_file()
instances={level['net_instance_id'] for rank in parsed['rank_list'] for level in rank['level_list']}
assert len(instances)==1 and all(instances), 'All 16 devices must share the same current network instance'
instance=next(iter(instances))
boot_identity_checked=instance.startswith('os_')
if boot_identity_checked:assert instance=='os_'+Path('/proc/sys/kernel/random/boot_id').read_text().strip()
fresh_path=root/'rootinfo-current-reverified.json';assert not fresh_path.exists();fresh_path.write_bytes(fresh)
target=Path('/etc/hccl_rootinfo.json');created=False
if target.exists():assert json.loads(target.read_bytes())==parsed, 'Existing topology differs; never overwrite'
else:
 fd,tmp=tempfile.mkstemp(prefix='.ep16-rootinfo-',dir='/etc')
 try:
  with os.fdopen(fd,'wb') as out:
   os.fchmod(out.fileno(),0o644);out.write(data);out.flush();os.fsync(out.fileno())
  os.link(tmp,target);created=True
 finally:Path(tmp).unlink(missing_ok=True)
assert hashlib.sha256(target.read_bytes()).hexdigest()==digest
record=dict(status='RESTORED_AND_CURRENT_TOPOLOGY_VERIFIED',device_launch=False,path=str(target),sha256=digest,created=created,source=str(saved),fresh_sdk_topology_equal=True,network_instance_count=len(instances),boot_identity_checked=boot_identity_checked)
(root/'topology-restore-receipt.json').write_text(json.dumps(record,indent=2))
p=root/'benchmark-receipt.json';d=json.loads(p.read_text())
assert d['status']=='FAIL' and not d.get('active') and not d['results']
assert d['runs']['direct']['status']=='EXITED' and d['runs']['direct']['exit_code']==1
archive=root/('init-failure-'+str(time.time_ns()));archive.mkdir();(archive/'benchmark-receipt.json').write_text(p.read_text())
for source in [root/'results/direct',root/'direct-benchmark.log']:
 if source.exists():source.rename(archive/source.name)
d.update(status='WAITING_FOR_IDLE',device_launch=False,runs={},phase='direct',topology_repair=record)
p.write_text(json.dumps(d,indent=2));print(json.dumps(record,separators=(',',':')))
'''
ssh=find_ssh('90.90.93.81')
# Match the SDK's CANN dependencies for the host-only topology query.
wrapped='import subprocess,sys\nq=subprocess.run(["bash","--noprofile","--norc","-c",'+repr('source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\npython3 -')+'],input='+repr(CODE)+',text=True,capture_output=True)\nsys.stdout.write(q.stdout);sys.stderr.write(q.stderr);sys.exit(q.returncode)\n'
q=subprocess.run([*ssh,'python3 -'],input=wrapped,capture_output=True,text=True,timeout=180)
Path('topology-restore.stdout.log').write_text(q.stdout);Path('topology-restore.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Topology verification/restore incomplete; inspect saved evidence without replay'
assert json.loads(q.stdout.splitlines()[-1])['fresh_sdk_topology_equal']
code='VERSIONS=["direct"]\nROOT='+repr('/root/deepep-build-validation/ep16-wave-sparse-f2d2240-host81-bs128-v1')+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'remote_run_five_bench.py').read_text()
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=1200)
Path('topology-direct-resume.stdout.log').write_text(q.stdout);Path('topology-direct-resume.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Direct continuation incomplete; inspect saved benchmark receipt and active state without replay'
d=json.loads(q.stdout)
for value in d.get('correctness',{}).values():value.pop('model_errors',None)
print(json.dumps(d,separators=(',',':')))
