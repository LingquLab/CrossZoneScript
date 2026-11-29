"""Install the already built ordinary wheel and retain per-host GID correction."""
import argparse
import hashlib
import json
import pathlib
import re
import subprocess
BASE=pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/latest-a83011cb7e8a')
SHA='31a9644a669858c2dfbe83d9b72964fb732f76d6'
EXPECTED='ed63badc1c86531a0320ce3b3a2aa0ac18922655334aa701d4123c36c6334ba9'
REPO=BASE/'DeepEP'
def main(gid):
    claim=BASE/'perf31-install-receipt.json'
    assert not claim.exists(),'installation attempt exists; inspect saved state before repeating'
    result=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=30,check=True)
    assert sorted({int(x) for x in re.findall(r'No running processes found in NPU\s+(\d+)',result.stdout)})==list(range(16)),'devices occupied; no installation or NPU test started'
    report=json.loads((BASE/'compile31-result.json').read_text())
    wheel=pathlib.Path(report['wheel'])
    assert report['revision']==SHA and report['build_succeeded'] is True
    assert report['wheel_sha256']==EXPECTED and hashlib.sha256(wheel.read_bytes()).hexdigest()==EXPECTED
    subprocess.run(['git','diff','--quiet','HEAD'],cwd=REPO,check=True,timeout=20)
    with (BASE/'perf31-source.stdout').open('wb') as out,(BASE/'perf31-source.stderr').open('wb') as err:
        subprocess.run(['git','fetch','--no-recurse-submodules',str(BASE/'source-31a9644.bundle'),SHA],cwd=REPO,stdout=out,stderr=err,check=True,timeout=60)
        subprocess.run(['git','checkout','--detach',SHA],cwd=REPO,stdout=out,stderr=err,check=True,timeout=30)
    helper=BASE/'ops/remote_prepare.py'
    text,n=re.subn(r'^SHA = "[a-f0-9]{40}"$', 'SHA = "'+SHA+'"',helper.read_text(),flags=re.M)
    assert n==1
    helper.write_text(text)
    claim.write_text(json.dumps({'revision':SHA,'gid_index':gid,'wheel_sha256':EXPECTED,'stage':'installing'}))
    python=BASE/'.venv/bin/python'
    with (BASE/'perf31-install.stdout').open('wb') as out,(BASE/'perf31-install.stderr').open('wb') as err:
        subprocess.run([str(python),'-m','pip','install','--no-index','--no-deps','--force-reinstall',str(wheel)],cwd=BASE,stdout=out,stderr=err,check=True,timeout=120)
    package=BASE/'.venv/lib/python3.11/site-packages/deep_ep'
    info=json.loads((package/'_build_info.json').read_text())
    assert info.get('ll_reference_profile') is False,'ordinary performance wheel required'
    header=package/'_kernel_src/shmem/src/device/gm2gm/engine/rdma_backends/rdma_device_backend_hns_1825.hpp'
    original=header.read_bytes()
    text,n=re.subn(r'constexpr uint32_t ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX = 1;', 'constexpr uint32_t ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX = '+str(gid)+';',original.decode())
    assert n==1
    header.write_text(text)
    cache=BASE/('jit-cache-31a9644-perf14-gid'+str(gid))
    assert not cache.exists()
    old=BASE/'gid-fix.json';backup=BASE/'gid-fix-before31-install14.json'
    assert not backup.exists()
    backup.write_bytes(old.read_bytes())
    fix={'prepared':True,'base_revision':SHA,'gid_index':gid,'package':str(package),'jit_header':str(header),'original_header_sha256':hashlib.sha256(original).hexdigest(),'effective_header_sha256':hashlib.sha256(header.read_bytes()).hexdigest(),'jit_cache':str(cache),'base_wheel_sha256':EXPECTED,'local_change':'SHMEM device SQ doorbell GID constexpr only'}
    old.write_text(json.dumps(fix))
    report={'installed':True,'revision':SHA,'wheel_sha256':EXPECTED,'gid_index':gid,'reference_profile':False,'source_sha256':info['source_sha256'],'jit_cache':str(cache)}
    claim.write_text(json.dumps(report))
    print(json.dumps(report),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--gid',type=int,choices=(1,2),required=True);a=p.parse_args();main(a.gid)
