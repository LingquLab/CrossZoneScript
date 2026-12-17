import hashlib,json,os,shlex,subprocess
from pathlib import Path

root=Path('/dev/shm/dispatch-full-babd8e0-9deb6eb9')
source=root/'src'
sdk=Path('/dev/shm/tilexr-warm20-measure80-4abdd6b8-2f00de73-v1/install')
library=sdk/'lib/libtile-comm.so'
assert hashlib.sha256(library.read_bytes()).hexdigest()=='bf8bd77292fd6899adcace6e45edc64465242bd3084f5fcb8dce565c1cc9d98f'
digest=hashlib.sha256()
for p in sorted((sdk/'include').rglob('*')):
    if p.is_file():digest.update(str(p.relative_to(sdk/'include')).encode()+b'\0'+p.read_bytes())
headers=digest.hexdigest()
prefix=root/'sdk'
(prefix/'lib64').mkdir(parents=True,exist_ok=True)
for dst,target in [(prefix/'include',sdk/'include'),(prefix/'lib64/libtile-comm.so',library)]:
    if dst.is_symlink():assert dst.resolve()==target.resolve()
    elif not dst.exists():dst.symlink_to(target)
    else:raise RuntimeError('Unexpected existing SDK view '+str(dst))
cann=Path('/usr/local/Ascend/cann-9.3.0.P257')
cxx=cann/'tools/hcc/bin/aarch64-target-linux-gnu-g++'
runtime_lib=subprocess.check_output([str(cxx),'-print-file-name=libstdc++.so.6'],text=True).strip()
runtime_libdir=str(Path(runtime_lib).resolve().parent)
envfile=root/'runtime-env.sh'
envfile.write_text('source '+shlex.quote(str(cann/'set_env.sh'))+'\n'+
    'export PATH=/usr/local/python3.12.13/bin:$PATH\n'+
    'export LD_LIBRARY_PATH='+shlex.quote(runtime_libdir+':'+str(sdk/'lib'))+':$LD_LIBRARY_PATH\n'+
    'export PYTHONPATH='+shlex.quote(str(source)+':'+str(source/'tests'))+'\n'+
    '\n'.join('export '+key+'='+shlex.quote(value) for key,value in {
        'DG_JIT_CACHE_DIR':str(root/'jit'),'ASCEND_PROCESS_LOG_PATH':str(root/'device-logs'),
        'ASCEND_WORK_PATH':str(root/'device-work'),'TMPDIR':str(root/'tmp'),
        'OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','TASK_QUEUE_ENABLE':'0',
        'PYTHONNOUSERSITE':'1','PYTHONDONTWRITEBYTECODE':'1'}.items())+'\n')
for name in ('jit','device-logs','device-work','tmp'):(root/name).mkdir(exist_ok=True)
setup='source '+shlex.quote(str(envfile))+' && '
check="import ctypes,deep_gemm,json; from pathlib import Path; assert Path(deep_gemm._C.__file__).parent==Path("+repr(str(source/'deep_gemm'))+"); lib=ctypes.CDLL("+repr(str(library))+",mode=ctypes.RTLD_GLOBAL); print(json.dumps(dict(extension=deep_gemm._C.__file__,fast_wqe=deep_gemm._C._tilexr_fast_wqe_version,sdk_load=True)))"
p=subprocess.run(['bash','-lc',setup+'/usr/local/python3.12.13/bin/python3 -c '+shlex.quote(check)],cwd=source,capture_output=True,text=True,timeout=45)
if p.returncode:
    (root/'runtime-import.log').write_text(p.stdout+p.stderr)
    raise RuntimeError('RUNTIME_IMPORT_FAILED: '+p.stderr[-1800:])
runtime=json.loads(p.stdout.splitlines()[-1])
results=[]
for order in (0,1):
    output=root/('full-order'+str(order)+'.rel.o')
    stamp=root/('full-order'+str(order)+'.json')
    if stamp.is_file():
        saved=json.loads(stamp.read_text())
        assert saved['headers']==headers and saved['object_sha256']==hashlib.sha256(output.read_bytes()).hexdigest()
        results.append(saved);continue
    cmd=[str(cann/'bin/bisheng'),'-O2','--npu-arch=dav-3510','--cce-aicore-only',
         '-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false',
         '--cce-disable-vf-stack-reserved-ubuf','-std=c++17','-DDEEP_GEMM_DISPATCH_SOURCE_CONTIGUOUS='+str(order),
         '-I'+str(source/'deep_gemm/include'),'-I'+str(prefix/'include'),
         '-I'+str(cann/'aarch64-linux/asc/include/adv_api'),
         '-I'+str(cann/'aarch64-linux/include/ascendc/include/adv_api'),
         str(source/'tests/dispatch_source_order_compile.asc'),'-o',str(output)]
    logpath=root/('full-order'+str(order)+'.log')
    with logpath.open('w') as log:
        p=subprocess.run(['bash','-lc',setup+shlex.join(cmd)],cwd=source,stdout=log,stderr=subprocess.STDOUT,timeout=180)
    if p.returncode:
        errors=[x for x in logpath.read_text(errors='replace').splitlines() if 'error:' in x.lower()]
        raise RuntimeError('DEVICE_COMPILE_FAILED order='+str(order)+' '+json.dumps(errors[:6]))
    saved=dict(order=order,headers=headers,object_sha256=hashlib.sha256(output.read_bytes()).hexdigest())
    stamp.write_text(json.dumps(saved));results.append(saved)
result=dict(status='CPU_RUNTIME_AND_DEVICE_COMPILE_PASS',npu_started=False,sdk_prefix=str(prefix),runtime=runtime,objects=results)
(root/'compiled.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
