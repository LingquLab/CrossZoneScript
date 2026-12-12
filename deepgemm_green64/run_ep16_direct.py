"""8p通过后，在65和66依次校验16p MTE及六端口Clos URMA。"""
import argparse
import concurrent.futures
import inspect
import json
from pathlib import Path

from deploy_four_direct import remote_script
from direct_ssh import DirectSSH
from prepare_clos_rootinfo import filter_ipv4, PARSER_BLOBS, PROBE
from session_ssh import HELPER

IMAGE='sha256:f8d97d2a40c1a3cc94c1f906d29e7ec26c81e7ee8d193508d1b64dcae1efe435'

INITIALIZE = r'''
import json,pathlib,socket,uuid
root=pathlib.Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs')
root.mkdir(exist_ok=True)
world=globals().get('WORLD',16)
run_id='ep'+str(world)+'-'+TRANSPORT+'-'+uuid.uuid4().hex[:12]
control=root/run_id
control.mkdir()
domain=121 if world==16 else 122
for _ in range(32):
    with socket.socket() as sock:
        sock.bind((HOST,0))
        port=sock.getsockname()[1]
    if port+domain>=65536:
        continue
    try:
        with socket.socket() as sock:
            sock.bind((HOST,port+domain))
        break
    except OSError:
        continue
else:
    raise RuntimeError('could not select bootstrap port')
print(json.dumps(dict(run_id=run_id,control=str(control),bootstrap_port=port,domain=domain)))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True)
    args=parser.parse_args()
    supplied=json.loads(args.args_file.read_text(encoding='utf-8'))
    hosts=supplied.get('hosts',['7.248.102.65','7.248.102.66'])
    assert hosts==['7.248.102.65','7.248.102.66']
    ep8_file=Path.cwd()/'runs/pr3-green65-ep8-mte-smoke-20261212/2/execution/ep8-result.json'
    previous=json.loads(ep8_file.read_text(encoding='utf-8'))
    assert previous['status']=='PASS' and previous['world_size']==8 and previous['ranks_verified']==8
    assert previous['image']==IMAGE and all(v=='idle' for v in previous['occupancy_after'].values())
    folder=Path(__file__).parent
    common=(folder/'smoke8_host.py').read_text(encoding='utf-8')
    worker=(folder/'smoke_multinode_host.py').read_text(encoding='utf-8')
    topology_script=(folder/'prepare_node_topology.py').read_text(encoding='utf-8')
    stages=[]
    with DirectSSH(args.args_file.parent/'direct-logs',HELPER) as ssh:
        for i,host in enumerate(hosts):
            prelude=('HOST='+repr(host)+'\nROOTINFO_FILTER='+repr(inspect.getsource(filter_ipv4))+
                     '\nPARSER_BLOBS='+repr(PARSER_BLOBS)+'\nROOTINFO_CPP='+repr(PROBE)+'\n')
            topology=ssh.run(host,remote_script(topology_script,prelude),'topology-'+str(i),timeout=300)
            assert topology.get('topology_verified') and topology['status']=='queried',topology
        for transport in ('mte','urma'):
            initial='HOST='+repr(hosts[0])+'\nTRANSPORT='+repr(transport)+'\n'+INITIALIZE
            initialized=ssh.run(hosts[0],initial,'initialize-'+transport,timeout=35)
            assert initialized['status']=='queried',initialized
            assert initialized['bootstrap_port']!=initialized['ssh_port']
            config={k:initialized[k] for k in ('run_id','control','bootstrap_port','domain')}
            config.update(hosts=hosts,transport=transport)
            def launch(item):
                i,host=item
                settings=dict(config,node=i,host=host)
                prelude='CONFIG='+repr(settings)+'\nCOMMON='+repr(common)+'\n'
                return ssh.run(host,remote_script(worker,prelude),transport+'-node'+str(i),timeout=1150)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                replies=list(pool.map(launch,enumerate(hosts)))
            retrieve="""import json,pathlib
p=pathlib.Path("""+repr(config['control'])+""")
nodes=[]
for i in range(2):
    result=p/f'node{i}-result.json'
    failed=p/f'node{i}-failed.json'
    if result.is_file(): nodes.append(json.loads(result.read_text()))
    elif failed.is_file(): nodes.append(dict(status='FAIL',**json.loads(failed.read_text())))
    else: nodes.append(dict(node=i,status='UNVERIFIED'))
print(json.dumps(dict(nodes=nodes)))
"""
            collected=ssh.run(hosts[0],retrieve,'collect-'+transport,timeout=35)
            nodes=collected.get('nodes',[])
            report=dict(transport=transport,control_dir=config['control'],
                        bootstrap_port=config['bootstrap_port'],nodes=nodes)
            (args.args_file.parent/('ep16-'+transport+'.json')).write_text(json.dumps(report,indent=2))
            if len(nodes)!=2 or not all(n.get('status')=='PASS' and n.get('image')==IMAGE
                    and n.get('ranks_verified')==8 for n in nodes):
                reason=[n.get('diagnostics') or n.get('error') or reply.get('reason')
                        for n,reply in zip(nodes,replies)]
                raise RuntimeError('EP16 '+transport+' failed: '+str(reason)[:1800]+'; control='+config['control'])
            stages.append(report)
    baseline={row['rank']:row['output_sha256'] for n in stages[0]['nodes'] for row in n['records']}
    actual={row['rank']:row['output_sha256'] for n in stages[1]['nodes'] for row in n['records']}
    assert len(baseline)==16 and actual==baseline,'MTE/URMA output SHA256 differs'
    result=dict(status='PASS',image=IMAGE,world_size=16,rounds=3,transports=['mte','urma'],
                mte_urma_output_sha256_match=True,stages=stages,npu_workloads_started=True)
    (args.args_file.parent/'ep16-result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result),flush=True)


if __name__=='__main__':
    main()
