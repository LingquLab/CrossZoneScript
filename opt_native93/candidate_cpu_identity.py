import pathlib,json,hashlib,os,ctypes,resource,torch,torch_npu,deep_ep
from deep_ep._native import require_native
r=pathlib.Path(os.environ['MINIMAL_RUN_ROOT']);b=pathlib.Path(os.environ['MINIMAL_CANDIDATE_BUILD_ROOT']);package=pathlib.Path(deep_ep.__file__).parent
assert package.resolve().is_relative_to((b/'runtime/env').resolve()),str(package)
assert resource.getrlimit(resource.RLIMIT_NOFILE)[0]==65536
assert os.environ.get('DEEPEP_UBX_RDMA_GID_INDEX')=='1'
assert pathlib.Path(os.environ['ASCEND_HOME_PATH']).resolve().is_relative_to(pathlib.Path('/usr/local/Ascend/cann-9.3.0').resolve())
assert not os.environ.get('LD_PRELOAD') and not os.environ.get('PYTHONPATH') and not os.environ.get('SHMEM_ROOT')
assert not pathlib.Path('/etc/hccl_rootinfo.json').exists(),'System rootinfo appeared; stop before NPU'
expected=json.loads((r/'expected-build.json').read_text());assert b.resolve()==pathlib.Path(expected['root']).resolve();info=json.loads((package/'_build_info.json').read_text());assert info['cann']['version']=='9.3.0'
assert info['shmem']['revision']=='b41a8fa560b03ddfd9001052cd6002c6a28de809' and info['shmem']['build']['cann_version']=='9.3.0'
for n,sha in expected['CPU']['native_libraries'].items():assert hashlib.sha256((package/n).read_bytes()).hexdigest()==sha
for n,sha in expected['CPU']['bundled_libraries'].items():assert hashlib.sha256((package/'.libs'/n).read_bytes()).hexdigest()==sha
cache=pathlib.Path(os.environ['EP_JIT_CACHE_DIR']);assert cache==r/'jit-cache' and cache.is_dir() and not any(cache.iterdir()),'JIT cache is not fresh'
require_native('minimal_native_all93_cpu_identity');ctypes.CDLL('/usr/local/Ascend/cann-9.3.0/lib64/libhcomm.so',mode=ctypes.RTLD_GLOBAL)
assert not torch.npu.is_initialized()
paths=sorted({x.split()[-1] for x in pathlib.Path('/proc/self/maps').read_text().splitlines() if x.split() and x.split()[-1].startswith('/')})
assert not any('/cann-9.2.' in p or '/home/ubxtest/92T101/' in p for p in paths)
for p in paths:
 if pathlib.Path(p).name in expected['CPU']['bundled_libraries']:assert pathlib.Path(p).resolve().is_relative_to(b.resolve()),p
h=next(p for p in paths if pathlib.Path(p).name=='libhcomm.so');assert '/usr/local/Ascend/cann-9.3.0/' in h
out={'CPU_PASS':True,'NPU_initialized':False,'package':str(package),'nofile':list(resource.getrlimit(resource.RLIMIT_NOFILE)),'actual_hcomm':h,'JIT_CACHE_DIR':os.environ['EP_JIT_CACHE_DIR'],'LD_PRELOAD':None,'DEEPEP_UBX_RDMA_GID_INDEX':os.environ.get('DEEPEP_UBX_RDMA_GID_INDEX')}
(r/'launcher-cpu-identity.json').write_text(json.dumps(out,indent=2));print(json.dumps(out))
