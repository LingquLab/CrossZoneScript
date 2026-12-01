"""Create a separate runtime environment for the post-reset GID 1 retest."""
import hashlib
import ipaddress
import json
import os
import pathlib
import re
import subprocess
import sys

BASE=pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/cann930-dcd2752')
SHA='dcd2752567d0b6611ce43ba4802f639b2f3b4b82'
PYTHON=BASE/'.venv-repeat19/bin/python'

def gids():
    rows=[]
    for device in sorted(pathlib.Path('/sys/class/infiniband').glob('hrn5_*')):
        p=device/'ports/1'
        address=ipaddress.IPv6Address((p/'gids/1').read_text().strip())
        assert int(address) and not address.is_link_local
        assert (p/'gid_attrs/types/1').read_text().strip()=='RoCE v2'
        assert 'ACTIVE' in (p/'state').read_text()
        rows.append({'device':device.name,'port':1,'gid_index':1,'gid':str(address),'netdev':(p/'gid_attrs/ndevs/1').read_text().strip()})
    assert len(rows)==8,'expected eight active RoCE ports with valid GID 1'
    return rows

def step(command,label,timeout):
    with (BASE/(label+'.stdout')).open('wb') as out,(BASE/(label+'.stderr')).open('wb') as err:
        r=subprocess.run(list(map(str,command)),stdout=out,stderr=err,timeout=timeout,check=False)
    assert r.returncode==0,label+' failed; inspect saved evidence'

def main():
    assert os.environ.get('ASCEND_HOME_PATH')=='/usr/local/Ascend/cann-9.3.0'
    network=gids()
    assert not PYTHON.parent.parent.exists(),'repeat runtime exists; do not replay'
    assert not (BASE/'gid-fix-repeat19.json').exists()
    info=json.loads((BASE/'wheel-result.json').read_text())
    assert info['revision']==SHA and info['cann']=='9.3.0'
    wheel=pathlib.Path(info['wheel'])
    assert hashlib.sha256(wheel.read_bytes()).hexdigest()==info['wheel_sha256']
    step([sys.executable,'-m','venv','--system-site-packages',PYTHON.parent.parent],'repeat19-create-venv',60)
    step([PYTHON,'-m','pip','install','--no-index','--no-deps','--force-reinstall',wheel],'repeat19-install-wheel',120)
    package=PYTHON.parent.parent/'lib/python3.11/site-packages/deep_ep'
    build=json.loads((package/'_build_info.json').read_text())
    assert build['cann']=={'version':'9.3.0','timestamp':'20261125_143419403'}
    assert build['source_sha256']=='53f4061ad04c6c3c137712b2db188e73f3924d853d2b51088161aa31fdb846ff'
    assert build['ll_reference_profile'] is False
    header=package/'_kernel_src/shmem/src/device/gm2gm/engine/rdma_backends/rdma_device_backend_hns_1825.hpp'
    assert re.findall(r'constexpr\s+uint32_t\s+ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX\s*=\s*(\d+)',header.read_text())==['1']
    cache=BASE/'jit-cache-repeat19-gid1';assert not cache.exists()
    fix={'prepared':True,'base_revision':SHA,'gid_index':1,'package':str(package),'jit_header':str(header),'effective_header_sha256':hashlib.sha256(header.read_bytes()).hexdigest(),'jit_cache':str(cache),'base_wheel_sha256':info['wheel_sha256'],'local_change':'fresh wheel runtime using original SGID constant 1 on both hosts','cann_version':'9.3.0','roce_gid_snapshot':network}
    (BASE/'gid-fix-repeat19.json').write_text(json.dumps(fix))
    print(json.dumps({'prepared':True,'revision':SHA,'runtime':str(PYTHON),'wheel_sha256':info['wheel_sha256'],'gid_index':1,'header_modified':False,'network':network}),flush=True)

if __name__=='__main__':main()
