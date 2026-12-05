#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""将同一 wheel 部署至两个绿区容器，并发运行 EP16 最小 WRITE 功能用例。"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
from pathlib import Path
import shlex
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'urma48'))
from deploy_run import connect_recovery, remote
from pod_common import credentials
from build_via_bridge import REVISION, HOST, CONTAINER


def launch(node,client,master,root,container=CONTAINER):
    shell='set -e; source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh; exec '+shlex.join(['python3',container+'/functional_node.py',container,str(node),master])
    command=shlex.join(['timeout','-k','15','1200','docker','exec','-w',container,'deepep_test','bash','-lc',shell])
    stdin,out,err=client.exec_command(command,timeout=1230)
    stdin.close()
    raw,errors=out.read(64000),err.read(16000)
    rc=out.channel.recv_exit_status()
    (root/f'write-k1-node{node}.stdout.json').write_bytes(raw)
    (root/f'write-k1-node{node}.stderr.log').write_bytes(errors)
    row={'node':node,'status':'FAIL','launcher_exit':rc,'stderr_bytes':len(errors)}
    if raw:
        lines=[line for line in raw.decode(errors='replace').splitlines() if line.startswith('{')]
        if lines:row['execution']=json.loads(lines[-1])
    if rc==0 and not errors and row.get('execution',{}).get('status')=='PASS':row['status']='PASS'
    return row


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0,str(Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'/'urma-bench'/'ssh-deps'))
    root=Path.cwd()/'deep-urma-functional'/REVISION
    report={'revision':REVISION,'status':'FAIL','scope':'EP16 WRITE BS32 H5120 K1 flat64p 16x4','nodes':[]}
    clients=[];stage='build_evidence'
    try:
        build=json.loads((root/'container-build-result.json').read_text(encoding='utf-8'))
        assert build['status']=='PASS' and build['build']['revision']==REVISION
        assert build['build']['import_api_pass']
        wheel=build['build']['wheel_name'];digest=build['build']['wheel_sha256']
        assert Path(wheel).name==wheel
        stage='claim'
        with (root/'write-k1-deploy-run-attempt.json').open('x') as f:json.dump({'revision':REVISION},f)
        stage='connect'
        for node in (0,1):clients.append(connect_recovery(node,[]))
        stage='container_network'
        code="import json,subprocess; p=subprocess.run(['docker','inspect','deepep_test'],capture_output=True,text=True,timeout=15); assert p.returncode==0; d=json.loads(p.stdout)[0]; assert d['State']['Running']; assert d['HostConfig']['NetworkMode']=='host'; print(json.dumps({'running':True,'network':'host'}))"
        for client in clients:remote(client,code,25)
        stage='artifact_download'
        with clients[0].open_sftp() as sftp:
            sftp.get_channel().settimeout(120)
            sftp.get(HOST+'/wheel/'+wheel,str(root/wheel))
            sftp.get(HOST+'/source/tests/run_tilexr_urma_bench_ep64.py',str(root/'runner.py'))
        assert hashlib.sha256((root/wheel).read_bytes()).hexdigest()==digest
        runner_digest=hashlib.sha256((root/'runner.py').read_bytes()).hexdigest()
        assert runner_digest=='09af8c0f07a94109bd56991dadf1f43246aa27f6873521cc5fbc96f661b94d60'
        manifest={'revision':REVISION,'wheel':wheel,'files':{wheel:digest,'runner.py':runner_digest}}
        (root/'functional-manifest.json').write_text(json.dumps(manifest))
        stage='deploy'
        for node,client in enumerate(clients):
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(120)
                if node==1:sftp.mkdir(HOST,mode=0o700)
                sftp.put(str(root/wheel),HOST+'/'+wheel)
                sftp.put(str(root/'runner.py'),HOST+'/runner.py')
                sftp.put(str(root/'functional-manifest.json'),HOST+'/functional-manifest.json')
                sftp.put(str(Path(__file__).with_name('functional_node.py')),HOST+'/functional_node.py')
        stage='run'
        master=credentials()[0][0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(launch,node,client,master,root) for node,client in enumerate(clients)]
            report['nodes']=[f.result() for f in futures]
        if all(row['status']=='PASS' for row in report['nodes']):report['status']='PASS'
    except Exception as exc:report.update(stage=stage,error_type=type(exc).__name__)
    finally:
        for client in clients:client.close()
    (root/'write-k1-result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)
    return 0 if report['status']=='PASS' else 2


if __name__=='__main__':raise SystemExit(main())
