"""使用32p候选扩展，在65至68依次验证MTE及六端口Clos URMA。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
import time

from deploy_four_direct import remote_script
from direct_ssh import DirectSSH
from run_ep16_direct import INITIALIZE
from session_ssh import HELPER
from wait_and_run_ep16 import RESOURCE_QUERY
from fetch_ep32_source import CANDIDATE

IMAGE='sha256:f8d97d2a40c1a3cc94c1f906d29e7ec26c81e7ee8d193508d1b64dcae1efe435'
HOSTS=['7.248.102.'+str(i) for i in (65,66,67,68)]


def wait_for_devices(ssh,output,seconds,phase):
    deadline=time.monotonic()+seconds
    stable=0
    for poll in range(1,1+seconds//5):
        def query(item):
            index,host=item
            return ssh.run(host,RESOURCE_QUERY,f'{phase}-wait-{poll}-node{index}',timeout=35)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            nodes=list(pool.map(query,enumerate(HOSTS)))
        ready=all(r.get('status')=='queried' and r.get('all_idle') and
                  not r.get('regression_worker_active') for r in nodes)
        stable=stable+1 if ready else 0
        (output/'resource-wait.json').write_text(json.dumps(dict(phase=phase,nodes=nodes,stable_idle_checks=stable),indent=2))
        if stable>=2:
            return
        if time.monotonic()>=deadline:
            break
        time.sleep(min(15,max(0,deadline-time.monotonic())))
    raise RuntimeError('32-card idle window unavailable; inspect resource-wait.json')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,
                        help='配置candidate、hosts、build_iteration及wait_seconds，默认当前候选、65至68、2和900秒')
    args=parser.parse_args()
    requested=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert requested.get('candidate',CANDIDATE)==CANDIDATE
    assert requested.get('hosts',HOSTS)==HOSTS
    build_iteration=int(requested.get('build_iteration',2))
    wait_seconds=int(requested.get('wait_seconds',900))
    assert build_iteration>=1 and 15<=wait_seconds<=1800
    runs=Path.cwd()/'runs'
    build_file=args.args_file.parent/'build-result.json'
    if not build_file.is_file():
        build_file=runs/'pr3-green32-host-build-20261212'/str(build_iteration)/'execution/build-result.json'
    build=json.loads(build_file.read_text(encoding='utf-8'))
    assert build.get('candidate')==CANDIDATE and build.get('wheel_sha256'),build
    assert build['imported']['protocol_version']==2
    previous=json.loads((runs/'pr3-green65-66-ep16-mte-urma-20261212/3/execution/ep16-result.json').
                        read_text(encoding='utf-8'))
    assert previous['status']=='PASS' and previous['mte_urma_output_sha256_match']
    fleet=json.loads((runs/'pr3-verified-backup-unify-fleet-20261212/1/execution/fleet-result.json').
                     read_text(encoding='utf-8'))
    assert fleet['backup']['image_id']==IMAGE and fleet['backup']['archive_sha256']
    assert all(r['container']=='deepep-tilexr-pr3' and r['status']=='running' for r in fleet['containers'])
    folder=Path(__file__).parent
    common=(folder/'smoke8_host.py').read_text(encoding='utf-8')
    worker=(folder/'smoke_multinode_host.py').read_text(encoding='utf-8')
    attach=(folder/'attach_ep32_host.py').read_text(encoding='utf-8')
    phases=[]
    with DirectSSH(args.args_file.parent/'direct-logs',HELPER) as ssh:
        def prepare(host):
            payload='CONFIG='+repr(build)+'\nHOST='+repr(host)+'\n'
            return ssh.run(host,remote_script(attach,payload),'attach-'+host.rsplit('.',1)[1],timeout=240)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            prepared=list(pool.map(prepare,HOSTS))
        (args.args_file.parent/'prepared.json').write_text(json.dumps(prepared,indent=2))
        assert all(r.get('status')=='ready' and r.get('candidate')==CANDIDATE and
                   r.get('wheel_sha256')==build['wheel_sha256'] for r in prepared),prepared
        for transport in ('mte','urma'):
            wait_for_devices(ssh,args.args_file.parent,wait_seconds,transport)
            initialize=('HOST='+repr(HOSTS[0])+'\nWORLD=32\nTRANSPORT='+repr(transport)+'\n'+INITIALIZE)
            initialized=ssh.run(HOSTS[0],initialize,'initialize-'+transport,timeout=35)
            assert initialized['status']=='queried' and initialized['bootstrap_port']!=initialized['ssh_port']
            config={k:initialized[k] for k in ('run_id','control','bootstrap_port','domain')}
            config.update(hosts=HOSTS,transport=transport,candidate=CANDIDATE,host_work=build['host_work'],
                          wheel_sha256=build['wheel_sha256'],python='/run/pr3-ep32-build/venv/bin/python3',
                          python_site='/run/pr3-ep32-build/venv/lib/python3.12/site-packages',
                          test_source='/run/pr3-ep32-build/source')
            def launch(item):
                index,host=item
                settings=dict(config,host=host,node=index)
                prelude='CONFIG='+repr(settings)+'\nCOMMON='+repr(common)+'\n'
                return ssh.run(host,remote_script(worker,prelude),transport+'-node'+str(index),timeout=1150)
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                replies=list(pool.map(launch,enumerate(HOSTS)))
            read_results="""import json,pathlib
p=pathlib.Path("""+repr(config['control'])+""")
rows=[]
for node in range(4):
    result=p/f'node{node}-result.json'
    failed=p/f'node{node}-failed.json'
    if result.is_file():rows.append(json.loads(result.read_text()))
    elif failed.is_file():rows.append(dict(status='FAIL',**json.loads(failed.read_text())))
    else:rows.append(dict(node=node,status='UNVERIFIED'))
print(json.dumps(dict(nodes=rows)))
"""
            collected=ssh.run(HOSTS[0],read_results,'collect-'+transport,timeout=35)
            nodes=collected.get('nodes',[])
            phase=dict(transport=transport,bootstrap_port=config['bootstrap_port'],control_dir=config['control'],nodes=nodes)
            (args.args_file.parent/('ep32-'+transport+'.json')).write_text(json.dumps(phase,indent=2))
            if len(nodes)!=4 or not all(n.get('status')=='PASS' and n.get('candidate')==CANDIDATE and
                    n.get('ranks_verified')==8 and n.get('wheel_sha256')==build['wheel_sha256'] for n in nodes):
                errors=[n.get('diagnostics') or n.get('error') or reply.get('reason')
                        for n,reply in zip(nodes,replies)]
                raise RuntimeError('EP32 '+transport+' failed: '+str(errors)[:1700]+'; control='+config['control'])
            phases.append(phase)
    baseline={row['rank']:row['output_sha256'] for n in phases[0]['nodes'] for row in n['records']}
    actual={row['rank']:row['output_sha256'] for n in phases[1]['nodes'] for row in n['records']}
    assert len(baseline)==32 and actual==baseline,'32p MTE/URMA output SHA256 differs'
    result=dict(status='PASS',candidate=CANDIDATE,base_image=IMAGE,wheel_sha256=build['wheel_sha256'],
                world_size=32,rounds=3,mte_urma_output_sha256_match=True,stages=phases,npu_workloads_started=True)
    (args.args_file.parent/'ep32-result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result),flush=True)


if __name__=='__main__':
    main()
