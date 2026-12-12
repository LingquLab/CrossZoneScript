"""仅在构建节点准备固定源码及CPU构建，不启动算子测试。"""
import fcntl,hashlib,json,os,pathlib,shlex,signal,subprocess,sys,time,venv
work=pathlib.Path(CONFIG['work']);work.mkdir(parents=True,exist_ok=True)
logs=work/'logs';logs.mkdir(exist_ok=True)
lock=(work/'prepare-build.lock').open('a+');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
state=dict(candidate=CONFIG['candidate'],sdk_commit=CONFIG['sdk_commit'],npu_workloads_started=False);checkpoint=work/'build-state.json'
def update(stage,**values):
    state.update(stage=stage,updated=time.time(),**values)
    p=checkpoint.with_suffix('.tmp');p.write_text(json.dumps(state,indent=2)+'\n');p.replace(checkpoint)
    print(json.dumps(dict(stage=stage,**values)),flush=True)
def command(args,label,cwd=None,timeout=180,env=None):
    path=logs/(label+'.log')
    with path.open('wb') as log:
        child=subprocess.Popen(args,cwd=cwd,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        try:rc=child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid,signal.SIGTERM)
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait(timeout=3)
            rc=124
    return rc,path
counter=0
def git(args,label,network=False):
    global counter
    counter+=1
    modes=['','http://141.1.209.5:9999'] if network else ['']
    for index,proxy in enumerate(modes):
        flags=['git','-c','http.sslVerify=false','-c','credential.helper=','-c','http.proxy='+proxy]
        env=os.environ.copy();env.update(GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='never')
        rc,path=command(flags+args,label+'-'+str(counter)+'-'+str(index),timeout=210 if network else 60,env=env)
        if rc==0:return
    raise RuntimeError(label+' failed '+path.read_text(errors='replace')[-1800:])
def checkout(url,path,revision,submodules):
    path=pathlib.Path(path)
    if not (path/'.git').exists():
        if path.exists():assert not any(path.iterdir()),'existing_source_not_git '+str(path)
        path.mkdir(parents=True,exist_ok=True)
        git(['init',str(path)],'git-init')
        git(['-C',str(path),'remote','add','origin',url],'git-origin')
    actual=subprocess.check_output(['git','-C',str(path),'remote','get-url','origin']).decode().strip()
    assert actual==url,'unexpected_source_origin'
    found=subprocess.run(['git','-C',str(path),'cat-file','-e',revision+'^{commit}'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0
    if not found:git(['-C',str(path),'fetch','--depth','1','origin',revision],'git-fetch',True)
    current=subprocess.run(['git','-C',str(path),'rev-parse','--verify','HEAD'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    if current.returncode==0:assert current.stdout.decode().strip()==revision,'existing_source_revision_changed'
    else:git(['-C',str(path),'checkout','--detach',revision],'git-checkout')
    if submodules:git(['-C',str(path),'submodule','update','--init','--depth','1','--',*submodules],'git-submodules',True)
    assert subprocess.check_output(['git','-C',str(path),'rev-parse','HEAD']).decode().strip()==revision
    return path
try:
    source=checkout('https://github.com/LingquLab/DeepGEMM-Ascend.git',work/'DeepGEMM-Ascend',CONFIG['candidate'],['third-party/deep-jit','third-party/magic_enum'])
    sdk=work/'TileXR';sdk_source=checkout('https://github.com/LingquLab/TileXR.git',sdk/'source',CONFIG['sdk_commit'],['3rdparty/spdlog'])
    update('sources_verified',source=str(source),sdk_source=str(sdk_source))
    python='/usr/local/python3.12.16/bin/python3';pyroot='/usr/local/python3.12.16';site=pyroot+'/lib/python3.12/site-packages'
    def setup(cann):
        return 'set -e; source '+shlex.quote(cann+'/set_env.sh')+'; export OMP_NUM_THREADS=1 TORCH_DEVICE_BACKEND_AUTOLOAD=1; export PYTHONPATH='+shlex.quote(site)+':"${PYTHONPATH:-}"; export LD_LIBRARY_PATH='+shlex.quote(site+'/torch_npu/lib:'+site+'/torch/lib:'+cann+'/lib64:'+cann+'/lib64/plugin/opskernel:'+cann+'/lib64/plugin/nnengine:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64:'+pyroot+'/lib')+':"${LD_LIBRARY_PATH:-}"; '
    profiles=[]
    for index,cann in enumerate(['/usr/local/Ascend/cann-9.3.0','/usr/local/Ascend/cann-9.2.1']):
        if not pathlib.Path(cann+'/set_env.sh').is_file():continue
        payload='CONFIG='+repr(dict(cann=cann,sdk_source=str(sdk_source)))+'\n'+CANN_PROBE
        args=['/bin/bash','--noprofile','--norc','-c',setup(cann)+'exec '+shlex.join([python,'-c',payload])]
        rc,path=command(args,'cann-profile-'+str(index),timeout=100)
        if rc:profiles.append(dict(cann=cann,eligible=False,error=path.read_text(errors='replace')[-1200:]));continue
        try:profiles.append(json.loads(path.read_text().splitlines()[-1]))
        except ValueError:profiles.append(dict(cann=cann,eligible=False,error='invalid_profile_output'))
    update('toolkit_profiles_checked',profiles=profiles)
    full=[p for p in profiles if p.get('eligible') and p.get('syrk_header') and p.get('syrk_symbols')]
    eligible=full or [p for p in profiles if p.get('eligible')]
    assert eligible,'no_matching_toolkit_profile'
    chosen=eligible[0];cann=chosen['cann'];gpp=chosen['compiler'];gcc=gpp[:-3]+'gcc' if gpp.endswith('g++') else '/usr/bin/gcc'
    patches=[]
    if not chosen['syrk_header']:
        path=source/'csrc/apis/aclnn.hpp';text=path.read_text()
        if '#define DEEP_GEMM_HAS_ACLNN_GEMM_SYRK' not in text:
            changes=[('#include <aclnnop/aclnn_gemm_syrk.h>','#if __has_include(<aclnnop/aclnn_gemm_syrk.h>)\n#include <aclnnop/aclnn_gemm_syrk.h>\n#define DEEP_GEMM_HAS_ACLNN_GEMM_SYRK 1\n#else\n#define DEEP_GEMM_HAS_ACLNN_GEMM_SYRK 0\n#endif'),('static void batched_syrk(const torch::Tensor& a, const torch::Tensor& d) {','#if DEEP_GEMM_HAS_ACLNN_GEMM_SYRK\nstatic void batched_syrk(const torch::Tensor& a, const torch::Tensor& d) {'),('static void batched_symm(','#endif\n\nstatic void batched_symm('),('    m.def("batched_syrk", batched_syrk, py::arg("a"), py::arg("d"));','#if DEEP_GEMM_HAS_ACLNN_GEMM_SYRK\n    m.def("batched_syrk", batched_syrk, py::arg("a"), py::arg("d"));\n#endif')]
            for old,new in changes:assert text.count(old)==1,old;text=text.replace(old,new,1)
            path.write_text(text)
            path=source/'deep_gemm/__init__.py';text=path.read_text();assert text.count('batched_syrk, ')==1;path.write_text(text.replace('batched_syrk, ','',1))
        patches=['csrc/apis/aclnn.hpp: optional SYRK guard','deep_gemm/__init__.py: optional SYRK import']
    virtual=work/'venv'
    if not (virtual/'bin/python3').exists():venv.EnvBuilder(system_site_packages=True,with_pip=True).create(virtual)
    for path in [work/'tmp',work/'cache/pip',work/'wheels',sdk/'install']:path.mkdir(parents=True,exist_ok=True)
    envfile=work/'runtime.env.sh'
    include_flags=' '.join('-isystem '+shlex.quote(path) for path in chosen['system_include_dirs'])
    lines=[setup(cann).rstrip('; '), 'export CC='+shlex.quote(gcc),'export CXX='+shlex.quote(gpp),'export CPPFLAGS='+shlex.quote(include_flags),'export CXXFLAGS='+shlex.quote(include_flags),'export MAX_JOBS=2','export PYTHONPATH='+shlex.quote(str(virtual/'lib/python3.12/site-packages'))+':"$PYTHONPATH"','export LD_LIBRARY_PATH='+shlex.quote(str(sdk/'install/lib64'))+':"$LD_LIBRARY_PATH"','unset DG_JIT_DEBUG DG_JIT_DUMP_ASM DG_JIT_KERNEL_DEBUG_INFO DG_JIT_LAUNCH_TIMEOUT DG_JIT_PRINT_COMPILER_COMMAND DG_JIT_PRINT_LOAD_TIME']
    envfile.write_text('\n'.join(lines)+'\n')
    def shell(args,label,cwd=None,timeout=1200):
        command_text='set -e; source '+shlex.quote(str(envfile))+'; export TMPDIR='+shlex.quote(str(work/'tmp'))+' PIP_CACHE_DIR='+shlex.quote(str(work/'cache/pip'))+'; '+shlex.join(args)
        rc,path=command(['/bin/bash','--noprofile','--norc','-c',command_text],label,cwd,timeout)
        if rc:raise RuntimeError(label+' failed '+path.read_text(errors='replace')[-2200:])
        return path
    update('building_tilexr',selected_toolkit=chosen,compatibility_patches=patches)
    shell(['cmake','-S',str(sdk_source),'-B',str(sdk/'build'),'-DCMAKE_BUILD_TYPE=Release','-DCMAKE_INSTALL_PREFIX='+str(sdk/'install'),'-DCMAKE_INSTALL_LIBDIR=lib64','-DTILEXR_BUILD_UNITEST=OFF','-DTILEXR_BUILD_EP=OFF','-DTILEXR_BUILD_MEGA_MOE=OFF','-DBUILD_TESTING=OFF'],'tilexr-configure')
    shell(['cmake','--build',str(sdk/'build'),'-j4'],'tilexr-build')
    shell(['cmake','--install',str(sdk/'build')],'tilexr-install')
    if not (sdk/'install/lib64').exists() and (sdk/'install/lib').is_dir():(sdk/'install/lib64').symlink_to('lib',target_is_directory=True)
    library=sdk/'install/lib64/libtile-comm.so';assert library.is_file()
    update('building_deepgemm')
    shell(['env','TORCH_DEVICE_BACKEND_AUTOLOAD=0',str(virtual/'bin/python3'),'-m','pip','wheel','--no-build-isolation','--no-deps','.', '-w',str(work/'wheels')],'deepgemm-wheel',source)
    wheels=sorted((work/'wheels').glob('deep_gemm-*.whl'),key=lambda p:p.stat().st_mtime_ns);assert wheels;wheel=wheels[-1]
    shell([str(virtual/'bin/python3'),'-m','pip','install','--force-reinstall','--no-deps',str(wheel)],'deepgemm-install',work)
    check='import ctypes,deep_gemm,json,pathlib,torch; assert deep_gemm.__file__.startswith('+repr(str(virtual))+'); lib=ctypes.CDLL('+repr(str(library))+',mode=ctypes.RTLD_GLOBAL); getattr(lib,"_Z30TileXRCommHostAllGatherTimeoutPvPKvmS_j"); assert deep_gemm._C._tilexr_combine_protocol_version==2; print(json.dumps(dict(module=deep_gemm.__file__,extension=deep_gemm._C.__file__,protocol_version=deep_gemm._C._tilexr_combine_protocol_version,torch_process_group_initialized=torch.distributed.is_initialized(),workspace_bytes={str(w):deep_gemm._C.get_symm_buffer_size_for_mega_moe(w,384,32,6,5120,2304,"fp8xfp4","swiglu",1,0,w!=8)[0] for w in [8,16,64]})))'
    checked=shell([str(virtual/'bin/python3'),'-c',check],'final-import',pathlib.Path('/run/pr3'))
    imported=json.loads(checked.read_text().splitlines()[-1])
    changed=subprocess.check_output(['git','-C',str(source),'diff','--numstat']).decode().splitlines()
    result=dict(candidate=CONFIG['candidate'],sdk_commit=CONFIG['sdk_commit'],source=str(source),sdk_source=str(sdk_source),sdk_install=str(sdk/'install'),python=str(virtual/'bin/python3'),runtime_env=str(envfile),selected_toolkit=chosen['cann'],wheel=str(wheel),wheel_sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(),sdk_library=str(library),sdk_library_sha256=hashlib.sha256(library.read_bytes()).hexdigest(),compatibility_patches=patches,tracked_source_changes=changed,imported=imported,npu_workloads_started=False)
    (work/'build-result.json').write_text(json.dumps(result,indent=2)+'\n');update('completed',result=result);print(json.dumps(result),flush=True)
except BaseException as error:
    update('failed',error_type=type(error).__name__,error=str(error)[-2400:]);raise
