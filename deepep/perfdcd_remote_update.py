"""Incremental rebuild in the session-owned environment, without dependency reinstallation."""
import argparse
import hashlib
import json
import os
import pathlib
import re
import subprocess
BASE = pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/latest-a83011cb7e8a')
SHA = 'dcd2752567d0b6611ce43ba4802f639b2f3b4b82'
REPO = BASE / 'DeepEP'
PYTHON = BASE / '.venv/bin/python'
WHEELS = BASE / ('wheels-' + SHA[:12])
def step(argv, label, timeout):
    with (BASE / ('perfdcd-' + label + '.stdout')).open('wb') as out, (BASE / ('perfdcd-' + label + '.stderr')).open('wb') as err:
        subprocess.run(list(map(str,argv)),cwd=REPO,stdout=out,stderr=err,timeout=timeout,check=True)
def prepare():
    status = subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=30,check=True)
    assert sorted({int(n) for n in re.findall(r'No running processes found in NPU\s+(\d+)',status.stdout)}) == list(range(16)), 'devices occupied; no update or test started'
    subprocess.run(['git','diff','--quiet','HEAD'],cwd=REPO,check=True,timeout=20)
    assert not WHEELS.exists(), 'attempt already prepared; inspect saved evidence'
    step(['git','fetch','--no-recurse-submodules',str(BASE/'source-dcd2752.bundle'),SHA],'fetch',120)
    step(['git','checkout','--detach',SHA],'checkout',30)
    helper=BASE/'ops/remote_prepare.py'
    text=helper.read_text()
    text,n=re.subn(r'^SHA = "[a-f0-9]{40}"$', 'SHA = "'+SHA+'"',text,flags=re.M)
    assert n==1
    helper.write_text(text)
    print(json.dumps({'prepared':True,'revision':SHA}),flush=True)
def build():
    os.environ.update(DEEPEP_NPU_ARCH='Ascend950',CMAKE_BUILD_PARALLEL_LEVEL='4',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',DEEPEP_LL_REFERENCE_PROFILE='OFF',PYTHONDONTWRITEBYTECODE='1')
    os.environ['PATH']=str(PYTHON.parent)+os.pathsep+os.environ.get('PATH','')
    for name in ('SHMEM_ROOT','CATLASS_ROOT'):
        os.environ.pop(name,None)
    WHEELS.mkdir()
    step([PYTHON,'-m','pip','wheel','--no-index','--no-build-isolation','--no-deps','-v','.', '-w',WHEELS],'wheel',1200)
    wheels=list(WHEELS.glob('*.whl'))
    assert len(wheels)==1
    wheel=wheels[0]
    report={'revision':SHA,'wheel':str(wheel),'wheel_sha256':hashlib.sha256(wheel.read_bytes()).hexdigest()}
    (BASE/'perfdcd-wheel-result.json').write_text(json.dumps(report))
    print(json.dumps(report),flush=True)
def install(gid):
    report=json.loads((BASE/'perfdcd-wheel-result.json').read_text())
    wheel=pathlib.Path(report['wheel'])
    assert report['revision']==SHA and hashlib.sha256(wheel.read_bytes()).hexdigest()==report['wheel_sha256']
    step([PYTHON,'-m','pip','install','--no-index','--no-deps','--force-reinstall',wheel],'install',120)
    package=BASE/'.venv/lib/python3.11/site-packages/deep_ep'
    header=package/'_kernel_src/shmem/src/device/gm2gm/engine/rdma_backends/rdma_device_backend_hns_1825.hpp'
    text=header.read_text()
    original_hash=hashlib.sha256(header.read_bytes()).hexdigest()
    text,n=re.subn(r'constexpr uint32_t ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX = 1;', 'constexpr uint32_t ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX = '+str(gid)+';',text)
    assert n==1
    header.write_text(text)
    cache=BASE/('jit-cache-'+SHA[:12]+'-gid'+str(gid))
    assert not cache.exists()
    old=BASE/'gid-fix.json'
    backup=BASE/'gid-fix-before-dcd2752.json'
    assert not backup.exists()
    backup.write_bytes(old.read_bytes())
    fix={'prepared':True,'base_revision':SHA,'gid_index':gid,'package':str(package),'jit_header':str(header),'original_header_sha256':original_hash,'effective_header_sha256':hashlib.sha256(header.read_bytes()).hexdigest(),'jit_cache':str(cache),'base_wheel_sha256':report['wheel_sha256'],'local_change':'SHMEM device SQ doorbell GID constexpr only'}
    old.write_text(json.dumps(fix))
    print(json.dumps({'installed':True,'revision':SHA,'gid_index':gid,'wheel_sha256':report['wheel_sha256']}),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('mode',choices=['prepare','build','install']); p.add_argument('--gid',type=int,choices=[1,2]); a=p.parse_args()
    if a.mode=='install':
        assert a.gid is not None
        install(a.gid)
    else:
        globals()[a.mode]()
