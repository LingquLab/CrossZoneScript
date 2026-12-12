"""在已验证的容器中编译独立32p Host wheel，输出到共享目录。"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import venv

work=Path('/run/pr3-ep32-build')
source=work/'source'
logs=work/'logs'
logs.mkdir(exist_ok=True)
archive=work/'source.tar'
assert hashlib.sha256(archive.read_bytes()).hexdigest()==CONFIG['archive_sha256']
assert CONFIG['candidate']=='0fae66abc27c8ecdd930f4636c8b178e476a3d67'
assert (Path('/opt/pr3/TileXR/install/lib64/libtile-comm.so')).is_file()
shutil.copytree('/opt/pr3/DeepGEMM-Ascend',source,dirs_exist_ok=True)
with tarfile.open(archive,'r:') as saved:
    assert saved.pax_headers.get('comment')==CONFIG['candidate']
    saved.extractall(source,filter='data')
for dependency in ('deep-jit','magic_enum'):
    assert (source/'third-party'/dependency/'include').is_dir()
# 复用8p/16p验证时的两处CANN 9.2.1兼容处理。
header=source/'csrc/apis/aclnn.hpp'
text=header.read_text()
replacements=[
    ('#include <aclnnop/aclnn_gemm_syrk.h>',
     '#if __has_include(<aclnnop/aclnn_gemm_syrk.h>)\n#include <aclnnop/aclnn_gemm_syrk.h>\n#define DEEP_GEMM_HAS_ACLNN_GEMM_SYRK 1\n#else\n#define DEEP_GEMM_HAS_ACLNN_GEMM_SYRK 0\n#endif'),
    ('static void batched_syrk(const torch::Tensor& a, const torch::Tensor& d) {',
     '#if DEEP_GEMM_HAS_ACLNN_GEMM_SYRK\nstatic void batched_syrk(const torch::Tensor& a, const torch::Tensor& d) {'),
    ('static void batched_symm(','#endif\n\nstatic void batched_symm('),
    ('    m.def("batched_syrk", batched_syrk, py::arg("a"), py::arg("d"));',
     '#if DEEP_GEMM_HAS_ACLNN_GEMM_SYRK\n    m.def("batched_syrk", batched_syrk, py::arg("a"), py::arg("d"));\n#endif')]
for old,new in replacements:
    assert text.count(old)==1,old
    text=text.replace(old,new,1)
header.write_text(text)
module=source/'deep_gemm/__init__.py'
text=module.read_text()
assert text.count('batched_syrk, ')==1
module.write_text(text.replace('batched_syrk, ','',1))
virtual=work/'venv'
if not (virtual/'bin/python3').is_file():
    venv.EnvBuilder(system_site_packages=True,with_pip=True).create(virtual)
python=str(virtual/'bin/python3')
env=dict(os.environ,TORCH_DEVICE_BACKEND_AUTOLOAD='0',TMPDIR=str(work/'tmp'))
(work/'tmp').mkdir(exist_ok=True)
(work/'wheels').mkdir(exist_ok=True)


def run(argv,label,cwd=work,timeout=180):
    log=logs/(label+'.log')
    with log.open('wb') as stream:
        result=subprocess.run(argv,cwd=cwd,env=env,stdin=subprocess.DEVNULL,
                              stdout=stream,stderr=stream,timeout=timeout)
    if result.returncode:
        raise RuntimeError(label+' failed; '+str(log)+'; '+log.read_text(errors='replace')[-1200:])
    return log


pip=[python,'-m','pip','--disable-pip-version-check']
parsers=sorted(str(p) for p in Path('/opt/pr3/wheels').glob('tree_sitter*.whl'))
assert len(parsers)==2
run(pip+['install','--no-index','--no-deps','--ignore-installed',*parsers],'parser-install')
env['PYTHONPATH']=str(virtual/'lib/python3.12/site-packages')+':/usr/local/python3.12.16/lib/python3.12/site-packages'
with tempfile.TemporaryDirectory(dir=work/'wheels',prefix='.build-') as tmp:
    run(pip+['wheel','--no-cache-dir','--no-index','--no-build-isolation','--no-deps','.',
             '-w',tmp],'host-wheel',source,2400)
    built,=Path(tmp).glob('deep_gemm-*.whl')
    wheel=work/'wheels'/built.name
    built.replace(wheel)
run(pip+['install','--no-index','--no-deps','--ignore-installed',str(wheel)],'host-install')
check="""import deep_gemm,json,pathlib,torch
assert pathlib.Path(deep_gemm._C.__file__).is_relative_to(pathlib.Path('/run/pr3-ep32-build/venv'))
assert deep_gemm._C._tilexr_combine_protocol_version==2
sizes={str(dispatch):deep_gemm._C.get_symm_buffer_size_for_mega_moe(32,384,32,6,5120,2304,'fp8xfp4','swiglu',1,0,dispatch)[0] for dispatch in (False,True)}
assert all(v>0 for v in sizes.values()) and not torch.distributed.is_initialized()
print(json.dumps(dict(extension=deep_gemm._C.__file__,protocol_version=2,workspace_bytes=sizes)))
"""
checked=run([python,'-c',check],'host-cpu-check')
result=dict(candidate=CONFIG['candidate'],source_tree=CONFIG['tree'],source_archive_sha256=CONFIG['archive_sha256'],
            source=str(source),python=python,wheel=str(wheel),wheel_sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(),
            imported=json.loads(checked.read_text().splitlines()[-1]),
            compatibility_patches=['csrc/apis/aclnn.hpp','deep_gemm/__init__.py'],npu_workloads_started=False)
(work/'build-result.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result),flush=True)
