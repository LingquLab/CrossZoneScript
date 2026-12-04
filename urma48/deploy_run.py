#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""部署同一套已验证产物并逐用例协调八机，首个失败后停止，不检查空闲卡。"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
from pathlib import Path
import shlex
import sys
import time

from pod_common import connect, credentials
from prepare import ROOT, REMOTE, REVISION


def remote(client, code, seconds=90):
    command = shlex.join(['timeout','-k','5',str(seconds),'python3','-c',code])
    stdin,out,err = client.exec_command(command,timeout=seconds+15)
    stdin.close()
    raw,errors = out.read(60000),err.read(12000)
    rc = out.channel.recv_exit_status()
    if rc or errors:
        raise RuntimeError('REMOTE_OPERATION_FAILED')
    return json.loads(raw)


def package(client, expected):
    code = '''import hashlib,json,tarfile
from pathlib import Path
root=Path(REMOTE)
expected=EXPECTED
for name,digest in expected.items():
    assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
names=['install/lib','bench-build/urma_bench','bench-build/urma_coalesce_kernel.o',
       'source/tools/urma_coalesce_bench/run.py']
files={}
for name in names:
    p=root/name
    for f in ([p] if p.is_file() else p.rglob('*')):
        if f.is_file():
            files[str(f.relative_to(root))]=hashlib.sha256(f.read_bytes()).hexdigest()
manifest={'revision':REVISION,'files':files}
(root/'runtime-manifest.json').write_text(json.dumps(manifest))
with tarfile.open(root/'runtime.tar.gz','w:gz',dereference=True) as tar:
    for name in names+['runtime-manifest.json']:
        tar.add(root/name,arcname=name)
archive=root/'runtime.tar.gz'
print(json.dumps({'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'bytes':archive.stat().st_size}))
'''.replace('REMOTE',repr(REMOTE)).replace('EXPECTED',repr(expected)).replace('REVISION',repr(REVISION))
    archive = remote(client,code,120)
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(120)
        sftp.get(REMOTE+'/runtime.tar.gz',str(ROOT/'runtime.tar.gz'))
    assert hashlib.sha256((ROOT/'runtime.tar.gz').read_bytes()).hexdigest()==archive['sha256']
    return archive


def deploy(node,client,build_node,archive):
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(120)
        if node!=build_node:
            sftp.mkdir(REMOTE,mode=0o700)
            sftp.put(str(ROOT/'runtime.tar.gz'),REMOTE+'/runtime.tar.gz')
        sftp.put(str(Path(__file__).with_name('remote_case.py')),REMOTE+'/remote_case.py')
    code = '''import hashlib,json,tarfile
from pathlib import Path
root=Path(REMOTE)
archive=root/'runtime.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest()==DIGEST
if EXTRACT:
    with tarfile.open(archive) as tar:
        for m in tar.getmembers():
            assert (root/m.name).resolve().is_relative_to(root.resolve())
            assert m.isfile() or m.isdir()
        tar.extractall(root,filter='data')
manifest=json.loads((root/'runtime-manifest.json').read_text())
assert manifest['revision']==REVISION
for name,digest in manifest['files'].items():
    assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
print(json.dumps({'node':NODE,'artifacts_match':True,'file_count':len(manifest['files'])}))
'''.replace('REMOTE',repr(REMOTE)).replace('DIGEST',repr(archive['sha256'])).replace('EXTRACT',repr(node!=build_node)).replace('REVISION',repr(REVISION)).replace('NODE',str(node))
    return remote(client,code,120)


def case_run(node,client,host,index,transport='rdma'):
    assert transport in ('rdma','mte')
    suffix='-mte' if transport=='mte' else ''
    command = shlex.join(['timeout','-k','10','380','python3',REMOTE+'/remote_case'+suffix+'.py',REMOTE,str(node),host,str(index),transport])
    stdin,out,err = client.exec_command(command,timeout=400)
    stdin.close()
    raw,errors = out.read(60000),err.read(16000)
    rc = out.channel.recv_exit_status()
    (ROOT/f'case{index+1:02}-node{node}{suffix}.stdout.json').write_bytes(raw)
    (ROOT/f'case{index+1:02}-node{node}{suffix}.stderr.log').write_bytes(errors)
    if errors or not raw:
        return {'node':node,'passed':False,'exit_code':rc,'stderr_bytes':len(errors)}
    report = json.loads(raw)
    assert report['node']==node and report['case_index']==index+1
    report['passed'] = report['passed'] and rc==0
    return report


def connect_recovery(node, events):
    import paramiko
    for attempt in range(1, 4):
        try:
            client = connect(node)
            client.get_transport().set_keepalive(15)
            events.append({'node': node, 'method': 'password', 'attempt': attempt, 'authenticated': True})
            return client
        except paramiko.AuthenticationException:
            events.append({'node': node, 'method': 'password', 'attempt': attempt, 'authenticated': False})
            if attempt < 3:
                time.sleep(3)
    hosts, user, _ = credentials()
    client = paramiko.SSHClient()
    known = Path.home() / '.ssh' / 'known_hosts'
    if known.exists():
        client.load_host_keys(str(known))
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(hosts[node], username=user, look_for_keys=True, allow_agent=True,
                       timeout=10, banner_timeout=10, auth_timeout=30)
        client.get_transport().set_keepalive(15)
        events.append({'node': node, 'method': 'existing_key', 'authenticated': True})
        return client
    except Exception as exc:
        events.append({'node': node, 'method': 'existing_key', 'authenticated': False,
                       'error_type': type(exc).__name__})
        client.close()
        raise


def main(resume_connect=False):
    logging.disable(logging.CRITICAL)
    prior=Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0,str(prior/'urma-bench'/'ssh-deps'))
    clients=[]
    report={'revision':REVISION,'status':'FAIL','completed_cases':[], 'occupancy_check':'SKIPPED_BY_USER'}
    stage='build_evidence'
    try:
        saved=json.loads((ROOT.parent/'first48-resume-build.json').read_text(encoding='utf-8'))
        assert saved['status']=='PASS' and saved['revision']==REVISION
        build_node=saved['build_node']
        if resume_connect:
            stage='verify_previous_connect_failure'
            previous=json.loads((ROOT.parent/'first48-first16.json').read_text(encoding='utf-8'))
            assert previous['stage']=='connect' and previous['error_type']=='AuthenticationException'
            assert not previous['completed_cases'] and not (ROOT/'deployment.json').exists()
            (ROOT.parent/'first48-first16-initial.json').write_text(json.dumps(previous),encoding='utf-8')
        stage='claim'
        marker='deploy-run-connect-recovery-attempt.json' if resume_connect else 'deploy-run-attempt.json'
        with (ROOT/marker).open('x') as stream:
            json.dump({'revision':REVISION,'indices':[1,16]},stream)
        stage='connect'
        # 顺序建连；仅在明确认证失败时重试一次，已建连接保持到阶段结束。
        import paramiko
        report['authentication']=[]
        for node in range(8):
            report['connecting_node']=node
            if resume_connect:
                client=connect_recovery(node,report['authentication'])
            else:
                try:
                    client=connect(node)
                except paramiko.AuthenticationException:
                    client=connect(node)
            clients.append(client)
        report.pop('connecting_node',None)
        stage='package'
        archive=package(clients[build_node],saved['build']['artifacts'])
        stage='deploy'
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures=[pool.submit(deploy,node,client,build_node,archive) for node,client in enumerate(clients)]
            deployed=[f.result() for f in futures]
        report['deployment']=deployed
        (ROOT/'deployment.json').write_text(json.dumps({'revision':REVISION,'archive':archive,'nodes':deployed}))
        hosts=credentials()[0]
        for index in range(16):
            stage=f'case{index+1:02}'
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures=[pool.submit(case_run,node,client,hosts[0],index) for node,client in enumerate(clients)]
                rows=[f.result() for f in futures]
            (ROOT/f'case{index+1:02}-all-nodes.json').write_text(json.dumps(rows))
            if not all(r['passed'] for r in rows):
                report['failed_case']={'index':index+1,'nodes':[{k:v for k,v in row.items() if k!='measurement'} for row in rows]}
                raise RuntimeError('CASE_FAILED')
            measurement=rows[0]['measurement']
            report['completed_cases'].append({'index':index+1,**measurement})
            (ROOT/'first16-progress.json').write_text(json.dumps(report))
        report['status']='PASS'
    except Exception as exc:
        report.update(stage=stage,error_type=type(exc).__name__)
    finally:
        for client in clients:
            client.close()
    (ROOT.parent/'first48-first16.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    # 完整轮次与账本保留在绿区；回传各平面的 P50 和耗时摘要。
    compact={k:v for k,v in report.items() if k!='completed_cases'}
    compact['completed_cases']=[{'index':r['index'],'case':r['case'],
        'gb_s_per_rank_p50':{p:s['p50'] for p,s in r['bandwidth_gb_s_per_rank'].items()},
        'slowest_rank_us_p50':r['slowest_rank_us']['p50']} for r in report['completed_cases']]
    print(json.dumps(compact),flush=True)
    return 0 if report['status']=='PASS' else 2


if __name__=='__main__':
    raise SystemExit(main())
