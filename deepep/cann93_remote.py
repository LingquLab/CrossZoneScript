"""Prepare fresh local clones and rebuild SDK/wheel under CANN 9.3.0 only."""
import argparse
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
BASE=pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/cann930-dcd2752')
OLD_BASE=BASE.parent/'latest-a83011cb7e8a'
REPO=BASE/'DeepEP'
SHA='dcd2752567d0b6611ce43ba4802f639b2f3b4b82'
CANN=pathlib.Path('/usr/local/Ascend/cann-9.3.0')
PYTHON=BASE/'.venv/bin/python'
PINS={'shmem':'b41a8fa560b03ddfd9001052cd6002c6a28de809','deep_jit':'65f513952b8771408a19202f65e36398522db6db','fmt':'40626af88bd7df9a5fb80be7b25ac85b122d6c21'}
def head(path):return subprocess.check_output(['git','-C',str(path),'rev-parse','HEAD'],text=True).strip()
def step(command,label,timeout,cwd=BASE):
    status={'stage':label,'revision':SHA,'cann':'9.3.0'}
    try:
        with (BASE/(label+'.stdout')).open('wb') as out,(BASE/(label+'.stderr')).open('wb') as err:
            result=subprocess.run(list(map(str,command)),cwd=cwd,stdout=out,stderr=err,timeout=timeout)
        status['exit_code']=result.returncode
    except subprocess.TimeoutExpired:status['error']='timeout; inspect saved stage and processes before retry'
    (BASE/(label+'.json')).write_text(json.dumps(status))
    assert status.get('exit_code')==0,label+' failed; inspect saved evidence'
def environment():
    assert pathlib.Path(os.environ.get('ASCEND_HOME_PATH','')).resolve()==CANN.resolve(),'selected CANN 9.3.0 environment required'
    os.environ.update(DEEPEP_NPU_ARCH='Ascend950',CMAKE_BUILD_PARALLEL_LEVEL='4',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',DEEPEP_LL_REFERENCE_PROFILE='OFF',PYTHONDONTWRITEBYTECODE='1')
    os.environ['PATH']=str(PYTHON.parent)+os.pathsep+os.environ.get('PATH','')
    for name in ('SHMEM_ROOT','CATLASS_ROOT','PYTHONPATH'):os.environ.pop(name,None)
def prepare():
    assert not (BASE/'prepare-result.json').exists() and not (REPO/'.git').exists(),'preparation exists; do not replay'
    step(['git','clone','--quiet','--no-checkout','--no-hardlinks','--no-recurse-submodules',OLD_BASE/'DeepEP',REPO],'clone-source',90)
    step(['git','-c','submodule.recurse=false','checkout','--quiet','--detach',SHA],'checkout-source',30,REPO)
    assert head(REPO)==SHA
    for name,pin in PINS.items():
        target=REPO/'third-party'/name
        step(['git','clone','--quiet','--no-checkout','--no-hardlinks','--no-recurse-submodules',OLD_BASE/'DeepEP/third-party'/name,target],'clone-'+name,90)
        step(['git','-c','submodule.recurse=false','checkout','--quiet','--detach',pin],'checkout-'+name,30,target)
        assert head(target)==pin
    # Seed the already downloaded exact JSON dependency; no server Internet access.
    relative=pathlib.Path('third-party/shmem/3rdparty/json/single_include/nlohmann/json.hpp')
    (REPO/relative).parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(OLD_BASE/'DeepEP'/relative,REPO/relative)
    step([sys.executable,'-m','venv','--system-site-packages',BASE/'.venv'],'create-venv',60)
    wheelhouse=OLD_BASE/'inputs/DeepEP-test-a83011cb7e8a/wheelhouse'
    assert wheelhouse.is_dir(),'cached offline build requirements missing'
    step([PYTHON,'-m','pip','install','--no-index','--find-links',wheelhouse,'-r',REPO/'requirements-build.txt'],'build-requirements',120)
    helper="import pathlib,subprocess\nBASE=pathlib.Path("+repr(str(BASE))+")\nREPO=BASE/'DeepEP'\nSHA="+repr(SHA)+"\ndef head(path):return subprocess.check_output(['git','-C',str(path),'rev-parse','HEAD'],text=True).strip()\n"
    (BASE/'ops/remote_prepare.py').write_text(helper)
    report={'prepared':True,'revision':SHA,'base':str(BASE),'selected_cann':str(CANN),'dependencies':PINS}
    (BASE/'prepare-result.json').write_text(json.dumps(report));print(json.dumps(report),flush=True)
def build():
    environment();assert head(REPO)==SHA
    assert not (BASE/'wheel-result.json').exists()
    # Fresh SHMEM tree: the upstream script only clears this isolated clone's build/install.
    step([PYTHON,'scripts/build_shmem.py'],'build-shmem',1200,REPO)
    sdk=json.loads((REPO/'third-party/shmem/install/shmem/deepep-sdk.json').read_text())
    assert sdk['revision']==PINS['shmem'] and sdk['build']['cann_version']=='9.3.0'
    wheels=BASE/'wheels';wheels.mkdir(exist_ok=False)
    step([PYTHON,'-m','pip','wheel','--no-index','--no-build-isolation','--no-deps','-v','.', '-w',wheels],'build-wheel',1500,REPO)
    wheel,=wheels.glob('*.whl')
    report={'built':True,'revision':SHA,'cann':'9.3.0','shmem_build':sdk['build'],'wheel':str(wheel),'wheel_sha256':hashlib.sha256(wheel.read_bytes()).hexdigest()}
    (BASE/'wheel-result.json').write_text(json.dumps(report));print(json.dumps(report),flush=True)
def install(gid):
    environment()
    assert not (BASE/'install-result.json').exists(),'installation already exists; inspect before repeating'
    report=json.loads((BASE/'wheel-result.json').read_text());wheel=pathlib.Path(report['wheel'])
    assert report['revision']==SHA and report['cann']=='9.3.0' and hashlib.sha256(wheel.read_bytes()).hexdigest()==report['wheel_sha256']
    step([PYTHON,'-m','pip','install','--no-index','--no-deps','--force-reinstall',wheel],'install-wheel',120)
    package=BASE/'.venv/lib/python3.11/site-packages/deep_ep'
    info=json.loads((package/'_build_info.json').read_text())
    assert info['cann']['version']=='9.3.0' and info['ll_reference_profile'] is False
    assert info['shmem']['build']['cann_version']=='9.3.0'
    header=package/'_kernel_src/shmem/src/device/gm2gm/engine/rdma_backends/rdma_device_backend_hns_1825.hpp'
    data=header.read_bytes();text=data.decode();old='constexpr uint32_t ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX = 1;'
    assert text.count(old)==1
    header.write_text(text.replace(old,old.replace('= 1;','= '+str(gid)+';')))
    cache=BASE/('jit-cache-gid'+str(gid));assert not cache.exists()
    fix={'prepared':True,'base_revision':SHA,'gid_index':gid,'package':str(package),'jit_header':str(header),'original_header_sha256':hashlib.sha256(data).hexdigest(),'effective_header_sha256':hashlib.sha256(header.read_bytes()).hexdigest(),'jit_cache':str(cache),'base_wheel_sha256':report['wheel_sha256'],'local_change':'SHMEM device SQ doorbell GID constexpr only','cann_version':'9.3.0'}
    (BASE/'gid-fix.json').write_text(json.dumps(fix))
    result={'installed':True,'revision':SHA,'cann':info['cann'],'shmem_build':info['shmem']['build'],'gid_index':gid,'wheel_sha256':report['wheel_sha256'],'source_sha256':info['source_sha256']}
    (BASE/'install-result.json').write_text(json.dumps(result));print(json.dumps(result),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=('prepare','build','install'));p.add_argument('--gid',type=int,choices=(1,2));a=p.parse_args()
    if a.mode=='install':assert a.gid is not None;install(a.gid)
    else:globals()[a.mode]()
