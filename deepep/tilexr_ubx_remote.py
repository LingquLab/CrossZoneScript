"""Verify offline archives and collect prerequisites in an isolated deployment."""
import argparse
import hashlib
import ipaddress
import json
import os
import pathlib
import re
import socket
import statistics
import subprocess
BASE=pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/tilexr-ubx-d54f5ef206e8')
SHA='d54f5ef206e8f980e1a9afd6ae9b0c7c8d7763d3'
RUNTIME='0797410beab1da40800611affc9c512cd42525ba'
def occupancy(wait=0):
    inventory=BASE/'env_list.json'
    inventory.write_text(json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'local-ep32','ssh':'local'}]}))
    command=['/usr/bin/python3',str(BASE/'ops/tilexr_npu_status.py'),str(inventory)]
    if wait:command+=['--wait-timeout',str(wait),'--interval','5']
    result=subprocess.run(command,capture_output=True,text=True,timeout=wait+40)
    (BASE/'occupancy-result.json').write_text(result.stdout)
    report=json.loads(result.stdout)
    print(json.dumps({'occupancy_exit':result.returncode,'checked_at':report.get('checked_at'),'safe_to_use':report.get('safe_to_use'),'summary':report.get('summary')}),flush=True)
    assert result.returncode==0 and report['safe_to_use'],'NPU devices busy or indeterminate; no test launched'

def network_bindings():
    result=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=30,check=True)
    lines=result.stdout.splitlines();devices=[]
    for i,line in enumerate(lines):
        m=re.match(r'^\|\s*(\d+)\s*\|\s*Ascend950PR\b',line)
        if not m:continue
        bus=re.search(r'([0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7])',' '.join(lines[i+1:i+3]));assert bus
        bdf=bus.group(1).lower();devices.append((bdf,int(m.group(1))))
    assert len(devices)==16 and len(set(x[1] for x in devices))==16
    nics=[]
    for p in pathlib.Path('/sys/class/infiniband').glob('hrn5_*'):
        port=p/'ports/1';gid=ipaddress.IPv6Address((port/'gids/1').read_text().strip())
        assert int(gid) and not gid.is_link_local and (port/'gid_attrs/types/1').read_text().strip()=='RoCE v2'
        nics.append((p.name,(p/'device').resolve().parts,str(gid)))
    bindings=[]
    for logical,(bus,device) in enumerate(sorted(devices)):
        path=pathlib.Path('/sys/bus/pci/devices')/bus;parts=path.resolve().parts
        scored=[]
        for name,nicparts,gid in nics:
            score=0
            for a,b in zip(parts,nicparts):
                if a!=b:break
                score+=1
            scored.append((score,name,gid))
        scored.sort(reverse=True);assert len(scored)>1 and scored[0][0]>scored[1][0],'ambiguous NPU/NIC PCI affinity'
        _,nic,gid=scored[0]
        bindings.append({'local_rank':logical,'device':device,'pci_bus':bus,'nic':nic,'gid_index':1,'gid':gid})
    assert all(len({x['nic'] for x in bindings[g:g+4]})==2 for g in range(0,16,4))
    return bindings

def preflight():
    assert (BASE/'build-result.json').is_file()
    build=json.loads((BASE/'build-result.json').read_text());assert build['revision']==SHA
    for artifact in build['artifacts']:
        assert hashlib.sha256(pathlib.Path(artifact['file']).read_bytes()).hexdigest()==artifact['sha256']
    assert not (BASE/'results/bs32-none-01').exists() and not (BASE/'test-receipt.json').exists(),'attempt exists; inspect saved results'
    occupancy(120)
    node=json.loads((BASE/'node.json').read_text());bindings=network_bindings()
    for port in range(node['port'],node['port']+514):
        with socket.socket() as s:s.bind(('0.0.0.0',port))
    report={'ready':True,'revision':SHA,'host_index':node['host_index'],'bindings':bindings,'profile_mode':'none','bs':32,'warmup':10,'measured':50}
    (BASE/'test-preflight.json').write_text(json.dumps(report));print(json.dumps(report),flush=True)

def test():
    assert not (BASE/'test-receipt.json').exists()
    occupancy()
    saved=json.loads((BASE/'test-preflight.json').read_text());bindings=network_bindings();assert saved['bindings']==bindings
    node=json.loads((BASE/'node.json').read_text());source=BASE/'source/dispatch/dispatch-release';output=BASE/'results/bs32-none-01'
    env=dict(os.environ)
    for key in list(env):
        if key.startswith(('TILEXR_','UBX_')) or key in ('ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES'):env.pop(key,None)
    env['TILEXR_RDMA_GID_INDEX']='1'
    env['LD_LIBRARY_PATH']=':'.join([str(BASE/'dispatch-build'),str(BASE/'runtime-install/lib'),'/usr/local/Ascend/driver/lib64/driver',env.get('LD_LIBRARY_PATH','')])
    command=['/usr/bin/python3',str(source/'tests/hardware/run_dispatch_node.py'),'--host-index',str(node['host_index']),'--local-ranks','16','--devices',*[str(x['device']) for x in bindings],'--nics',*[x['nic'] for x in bindings],'--coordinator',node['coordinator'],'--port',str(node['port']),'--build',str(BASE/'dispatch-build'),'--output',str(output),'--bs','32','--case-dir',str(source/'testcase/ep32-full'),'--profile-mode','none','--measured','50','--tick-hz','1000000000','--revision',SHA]
    receipt={'revision':SHA,'command':command,'gid_index':1,'profile_mode':'none','bindings':bindings}
    (BASE/'test-receipt.json').write_text(json.dumps(receipt))
    with (BASE/'test.stdout').open('wb') as out,(BASE/'test.stderr').open('wb') as err:
        r=subprocess.run(command,env=env,stdout=out,stderr=err,timeout=330)
    receipt['exit_code']=r.returncode;(BASE/'test-result.json').write_text(json.dumps(receipt))
    assert r.returncode==0,'Dispatch test failed; inspect preserved worker logs without replay'
    result=json.loads((output/'host-result.json').read_text());assert result['passed'] and len(result['ranks'])==16
    ranks=[]
    for rank in result['ranks']:
        assert rank['verified'] and rank['verified_rounds']==60
        path=output/('rank'+str(rank['rank']))
        rows=[json.loads(x) for x in (path/'rounds.jsonl').read_text().splitlines()]
        measured=[x['dispatch_kernel_us'] for x in rows if not x['warmup']];assert len(measured)==50
        queues=json.loads((path/'rdma-queues.json').read_text());last=rows[-1]
        volume=sum(x['payload_bytes'] for x in queues)/60
        ranks.append({'rank':rank['rank'],'samples':50,'mean_us':statistics.mean(measured),'median_us':statistics.median(measured),'min_us':min(measured),'max_us':max(measured),'rdma_payload_bytes_per_iteration':volume,'rdma_payload_bandwidth_GBps':volume/statistics.mean(measured)/1000,'rows':last['rows'],'mirror_bytes':last['mirror_bytes'],'cross_group_bytes':last['cross_group_bytes']})
    report={'test_passed':True,'revision':SHA,'runtime_revision':RUNTIME,'host_index':node['host_index'],'backend':'local_mte_remote_rdma','native':True,'kernel_version':SHA,'profile_mode':'none','round_barrier_enabled':True,'world_size':32,'bs':32,'warmup':10,'measured':50,'verified_rounds_per_rank':60,'run_directory':str(output),'rank_results':ranks}
    report['configuration']={k:last[k] for k in ('direct_expert_writes','single_dual_percent','double_dual_percent','kernel_symbol','route_distribution','payload_distribution')}
    (BASE/'performance-result.json').write_text(json.dumps(report));print(json.dumps(report),flush=True)
def step(args,label,timeout):
    with (BASE/(label+'.stdout')).open('wb') as out,(BASE/(label+'.stderr')).open('wb') as err:
        result=subprocess.run(list(map(str,args)),cwd=BASE,stdout=out,stderr=err,timeout=timeout)
    (BASE/(label+'.json')).write_text(json.dumps({'command':list(map(str,args)),'exit_code':result.returncode,'revision':SHA}))
    assert result.returncode==0,label+' failed; inspect saved logs'

def build():
    assert os.environ.get('ASCEND_HOME_PATH')=='/usr/local/Ascend/cann-9.3.0'
    assert not (BASE/'build-result.json').exists() and not (BASE/'runtime-build').exists(),'build attempt exists; inspect before replay'
    step(['cmake','-S',BASE/'runtime','-B',BASE/'runtime-build','-DCMAKE_BUILD_TYPE=Release','-DCMAKE_INSTALL_PREFIX='+str(BASE/'runtime-install'),'-DBUILD_TESTING=OFF','-DTILEXR_BUILD_UNITEST=OFF','-DTILEXR_BUILD_TESTS=OFF','-DTILEXR_BUILD_CHECKER=OFF'],'runtime-configure',180)
    cache=(BASE/'runtime-build/CMakeCache.txt').read_text()
    features=[x for x in cache.splitlines() if re.match(r'TILEXR_(HAVE_IB|IBV_EXTEND)',x)]
    assert 'TILEXR_HAVE_IBV_EXTEND_HEADER:INTERNAL=1' in cache,'required RDMA extension unavailable; inspect configure evidence'
    step(['cmake','--build',BASE/'runtime-build','-j4'],'runtime-build',900)
    step(['cmake','--install',BASE/'runtime-build'],'runtime-install',90)
    source=BASE/'source/dispatch/dispatch-release'
    step(['cmake','-S',source,'-B',BASE/'dispatch-build','-DCMAKE_BUILD_TYPE=Release','-DTILEXR_INSTALL='+str(BASE/'runtime-install'),'-DUBX_BUILD_ASCEND=ON','-DUBX_BUILD_HARDWARE_TESTS=ON','-DUBX_RDMA_DEBUG=OFF','-DBUILD_TESTING=OFF'],'dispatch-configure',120)
    step(['cmake','--build',BASE/'dispatch-build','-j4'],'dispatch-build',1200)
    step(['cmake','--install',BASE/'dispatch-build','--prefix',BASE/'dispatch-install'],'dispatch-install',90)
    artifacts=[]
    for p in [BASE/'runtime-install/lib/libtile-comm.so',*[BASE/'dispatch-build'/name for name in ('libubx_dispatch_host.so','ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','ubx_dispatch_hardware_ep32')]]:
        assert p.is_file();artifacts.append({'file':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size})
    report={'built':True,'deployed':True,'revision':SHA,'runtime_revision':RUNTIME,'rdma_features':features,'artifacts':artifacts}
    (BASE/'build-result.json').write_text(json.dumps(report));print(json.dumps(report),flush=True)
    print(json.dumps({'saved_npu_status_excerpt':(BASE/'npu-status.log').read_text()[:7500]}),flush=True)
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
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare','build','preflight','test']);a=p.parse_args();globals()[a.mode]()
