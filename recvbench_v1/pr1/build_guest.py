"""Build the merged checkout and both device paths without NPU initialization."""
import hashlib, io, json, os, re, shutil, subprocess, sys, sysconfig, tarfile
from pathlib import Path

ROOT=Path('/tmp/pr3-recvbench-20261217-pr1-r3')
OLD=Path('/tmp/codex-pr3-fw1-d7a9c0e-ep64-bs256-t1-20261216')
COMMIT='b9d29c2333310a83aa7e17b2dec68bfd06de2918'

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def digest(root):
 h=hashlib.sha256()
 for p in sorted(root.rglob('*.hpp')):h.update(p.relative_to(root).as_posix().encode()+b'\0');h.update(p.read_bytes())
 return h.hexdigest()
def run(name,cmd,timeout=300):
 p=subprocess.run(cmd,cwd=SOURCE,capture_output=True,timeout=timeout)
 (BUILD/(name+'.stdout')).write_bytes(p.stdout);(BUILD/(name+'.stderr')).write_bytes(p.stderr)
 (BUILD/(name+'-execution.json')).write_text(json.dumps(dict(exit=p.returncode)))
 if p.returncode:
  lines=p.stderr.decode(errors='replace').splitlines()
  selected=[s[:650] for s in lines if 'error:' in s or 'fatal error:' in s][:6]
  raise RuntimeError(json.dumps(dict(phase=name,exit=p.returncode,errors=selected or lines[-4:])))

assert not ROOT.exists(),'Existing build state: inspect effects instead of replaying'
ROOT.mkdir();BUILD=ROOT/'build';BUILD.mkdir();SOURCE=ROOT/'candidate';SOURCE.mkdir()
raw=sys.stdin.buffer.read();(BUILD/'source-archive-sha256.txt').write_text(hashlib.sha256(raw).hexdigest())
with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as t:
 for m in t.getmembers():
  assert not Path(m.name).is_absolute() and '..' not in Path(m.name).parts
  if m.isdir():continue
  assert m.isfile(),m.name
  p=SOURCE/m.name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(t.extractfile(m).read())
base=OLD/'DeepGEMM-Ascend-recv-v5-candidate'
for name in ('deep-jit','magic_enum'):
 target=SOURCE/'third-party'/name
 target.mkdir(parents=True,exist_ok=True)
 assert not list(target.iterdir()),('Unexpected submodule contents',name)
 shutil.copytree(base/'third-party'/name,target,dirs_exist_ok=True,ignore=shutil.ignore_patterns('.git','__pycache__','build'))
original=SOURCE/'csrc/apis/aclnn.hpp';assert sha(original)=='e5e16c1276ed0efe91292d4999d539fe6fd7d03b4b88851cbb3445fe21fe74d9'
compat=base/'csrc/apis/aclnn.hpp';assert sha(compat)=='b1e24c2c31e67887dba4adc274bd8298ce25384c3ee35bfbb973058f8b161825'
original.write_bytes(compat.read_bytes())
import torch, torch_npu, pybind11
from torch.utils.cpp_extension import include_paths, library_paths
cann=Path('/usr/local/Ascend/cann-9.2.1');torch_npu_root=Path(torch_npu.__file__).parent
extension=SOURCE/'deep_gemm'/('_C'+sysconfig.get_config_var('EXT_SUFFIX'))
includes=[SOURCE/'deep_gemm/include',SOURCE/'third-party/deep-jit/include',SOURCE/'third-party/magic_enum/include',cann/'include',torch_npu_root/'include',torch_npu_root/'include/third_party/acl/inc',Path(sysconfig.get_paths()['include']),Path(pybind11.get_include()),*map(Path,include_paths())]
libs=[cann/'lib64',torch_npu_root/'lib',*map(Path,library_paths())]
compiler=os.environ['CXX'];assert Path(compiler).is_file()
cmd=[compiler,'-std=c++20','-O1','-g0','-fPIC','-shared','-Wno-psabi','-Wno-deprecated-declarations','-DTORCH_EXTENSION_NAME=_C','-D_GLIBCXX_USE_CXX11_ABI='+str(int(torch.compiled_with_cxx11_abi())),*['-I'+str(p) for p in includes],str(SOURCE/'csrc/python_api.cpp'),'-o',str(extension),*['-L'+str(p) for p in libs],*['-Wl,-rpath,'+str(p) for p in libs],*['-l'+n for n in ('torch_python','torch','torch_cpu','c10','torch_npu','ascendcl','hccl_fwk','hccl','hcomm','opapi','dl')]]
(BUILD/'host-command.json').write_text(json.dumps(cmd));run('host-build',cmd,900)
assert extension.read_bytes()[:4]==b'\x7fELF'
# Import only checks the built bindings; no tensor/device/communicator creation.
code='import deep_gemm,json;from deep_gemm.mega import timer,dispatch_timer;assert timer.TIMER_PROTOCOL_VERSION==11;assert dispatch_timer.TIMER_PROTOCOL_VERSION==5;assert deep_gemm._C._dispatch_timer_protocol_version==5;print(json.dumps(dict(native=timer.TOTAL_BUFFER_SIZE,dispatch=dispatch_timer.TOTAL_BUFFER_SIZE)))'
env=dict(os.environ,PYTHONPATH=str(SOURCE));p=subprocess.run([sys.executable,'-c',code],cwd=SOURCE,env=env,capture_output=True,timeout=90)
(BUILD/'import.stdout').write_bytes(p.stdout);(BUILD/'import.stderr').write_bytes(p.stderr)
assert p.returncode==0,dict(phase='import',errors=p.stderr.decode(errors='replace').splitlines()[-5:])
# Reuse the exact qualified entry argument list, with the merged device headers.
old_template=Path('/tmp/pr3-recvbench-20261217-ep64-r8/build/candidate/kernel.asc')
assert old_template.is_file()
sources={'dispatch-urma':old_template.read_text()}
for name,urma in [('native-mte',0),('native-tilexr-urma',1)]:
 sources[name]=f'''#define DEEP_GEMM_OP_MODE 0
#define DEEP_GEMM_NATIVE_A4 0
#define DEEP_GEMM_COMBINE_URMA {urma}
#define DEEP_GEMM_COMBINE_TILEXR {urma}
#define DEEP_GEMM_COMBINE_URMA_PORT_MODE 6
#include <deep_gemm/mega_moe.hpp>
static void __instantiate() {{
 auto p = reinterpret_cast<void*>(&deep_gemm::mega_moe::mega_moe_impl<64,384,1,256,6,5120,2304,true,775,bfloat16_t,false,true,0,false,6,256,5120,false>);
}}
'''
objects={}
for name,text in sources.items():
 out=BUILD/name;out.mkdir();source=out/'kernel.asc';source.write_text(text)
 cmd=[str(cann/'bin/bisheng'),'-O2','--npu-arch=dav-3510','--cce-aicore-only','-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false','--cce-disable-vf-stack-reserved-ubuf','-std=c++17','-I'+str(SOURCE/'deep_gemm/include'),'-I'+str(OLD/'TileXR/include'),'-I'+str(cann/'aarch64-linux/asc/include/adv_api'),str(source),'-o',str(out/'kernel.rel.o')]
 run(name+'-compile',cmd,360)
 run(name+'-link',[str(cann/'bin/ld.lld'),'-m','aicorelinux','-Ttext','0','--no-mmap-output-file',str(out/'kernel.rel.o'),'-o',str(out/'kernel.o')])
 objects[name]=dict(bytes=(out/'kernel.o').stat().st_size,sha256=sha(out/'kernel.o'))
result=dict(status='PASS',commit=COMMIT,headers_sha256=digest(SOURCE/'deep_gemm/include'),host_extension_sha256=sha(extension),host_compiler=compiler,objects=objects,whole_source_unmodified=False,host_compatibility=dict(file='csrc/apis/aclnn.hpp',sha256=sha(original),scope='Previously qualified optional unsupported-SYRK guard only'),sdk_sha256=sha(OLD/'sdk-install/lib64/libtile-comm.so'),npu_workload_started=False)
(BUILD/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
