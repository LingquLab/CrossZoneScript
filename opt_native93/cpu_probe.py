import pathlib,json,os,ctypes,hashlib,torch,torch_npu,deep_ep
from deep_ep._native import require_native
root=pathlib.Path(os.environ['OPT_CANDIDATE_ROOT']);sdk=pathlib.Path(os.environ['OPT_SDK_ROOT']);package=pathlib.Path(deep_ep.__file__).parent
assert package.resolve().is_relative_to((root/'runtime/env').resolve()),str(package)
info=json.loads((package/'_build_info.json').read_text());assert info['cann']['version']=='9.3.0' and info['shmem']['revision']=='b41a8fa560b03ddfd9001052cd6002c6a28de809' and info['shmem']['build']['cann_version']=='9.3.0'
assert info['device_compiler_sha256']==os.environ['OPT_BISHENG_SHA']
expected=json.loads(os.environ['OPT_EXPECTED_LIBRARIES'])
for name,sha in expected.items():assert hashlib.sha256((package/'.libs'/name).read_bytes()).hexdigest()==sha and (package/'.libs'/name).read_bytes()==(sdk/'lib'/name).read_bytes()
require_native('optimization_CANN93_CPU_contract');ctypes.CDLL('/usr/local/Ascend/cann-9.3.0/lib64/libhcomm.so',mode=ctypes.RTLD_GLOBAL)
assert not torch.npu.is_initialized()
paths=sorted({x.split()[-1] for x in pathlib.Path('/proc/self/maps').read_text().splitlines() if x.split() and x.split()[-1].startswith('/')})
assert not any('/cann-9.2.' in x or '/92T101/' in x for x in paths)
for path in paths:
 if pathlib.Path(path).name in expected:assert pathlib.Path(path).resolve().is_relative_to(root.resolve()),path
h=next(x for x in paths if pathlib.Path(x).name=='libhcomm.so');assert '/usr/local/Ascend/cann-9.3.0/' in h
assert not any(pathlib.Path(os.environ['EP_JIT_CACHE_DIR']).iterdir())
native={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in package.glob('*.so')}
print(json.dumps({'CPU_PASS':True,'NPU_initialized':False,'package':str(package),'CANN':info['cann'],'SHMEM_build':info['shmem']['build'],'bundled_libraries':expected,'native_libraries':native,'device_compiler_sha256':info['device_compiler_sha256'],'actual_hcomm':h}))
