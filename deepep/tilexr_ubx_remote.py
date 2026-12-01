"""Verify offline archives and collect prerequisites in an isolated deployment."""
import argparse
import hashlib
import ipaddress
import json
import pathlib
import re
import subprocess
BASE=pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/tilexr-ubx-d54f5ef206e8')
SHA='d54f5ef206e8f980e1a9afd6ae9b0c7c8d7763d3'
RUNTIME='0797410beab1da40800611affc9c512cd42525ba'
def prepare():
    assert not (BASE/'prepare-result.json').exists(),'preparation exists; inspect before replay'
    manifest=json.loads((BASE/'inputs.json').read_text());assert manifest['revision']==SHA and manifest['runtime_revision']==RUNTIME
    for info in manifest['archives']:
        archive=BASE/'inputs'/info['file'];assert hashlib.sha256(archive.read_bytes()).hexdigest()==info['sha256']
        dest=BASE/info['name'] if info['name'] in ('source','runtime') else BASE/'runtime/3rdparty'/info['name']
        dest.mkdir(parents=True,exist_ok=True)
        assert not list(dest.iterdir()),'destination not empty: '+str(dest)
        subprocess.run(['tar','-xf',str(archive),'-C',str(dest)],check=True,timeout=90)
    cann=pathlib.Path('/usr/local/Ascend/cann-9.3.0');assert (cann/'set_env.sh').is_file()
    nics=[]
    for dev in sorted(pathlib.Path('/sys/class/infiniband').glob('hrn5_*')):
        port=dev/'ports/1';gids=[]
        for p in sorted((port/'gids').glob('*'),key=lambda p:int(p.name))[:128]:
            address=ipaddress.IPv6Address(p.read_text().strip())
            if int(address) and not address.is_link_local:gids.append({'index':int(p.name),'gid':str(address),'type':(port/'gid_attrs/types'/p.name).read_text().strip()})
        nics.append({'device':dev.name,'pci_path':str((dev/'device').resolve()),'numa_node':(dev/'device/numa_node').read_text().strip(),'gids':gids})
    for args,label in [(['npu-smi','info'],'npu-status'),(['npu-smi','info','-m'],'npu-mapping')]:
        r=subprocess.run(args,capture_output=True,text=True,timeout=30)
        (BASE/(label+'.log')).write_text(r.stdout+r.stderr)
        if label=='npu-status':idle=sorted({int(x) for x in re.findall(r'No running processes found in NPU\s+(\d+)',r.stdout)})
        else:mapping=r.stdout[:6000]
    report={'prepared':True,'revision':SHA,'runtime_revision':RUNTIME,'cann':(cann/'compiler/version.info').read_text()[:500],'nics':nics,'idle_npu_ids':idle,'npu_mapping':mapping,'driver_rdma_header_exists':pathlib.Path('/usr/local/Ascend/driver/include/ibv_extend.h').is_file(),'verbs_header_exists':pathlib.Path('/usr/include/infiniband/verbs.h').is_file()}
    (BASE/'prepare-result.json').write_text(json.dumps(report));print(json.dumps(report),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare']);a=p.parse_args();prepare()
