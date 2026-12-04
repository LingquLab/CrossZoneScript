#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""核对前次退出后切换 MTE 时钟同步，复用固定产物并保留独立测量记录。"""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import sys
from deploy_run import case_run, connect_recovery, remote
from pod_common import credentials
from prepare import ROOT, REMOTE, REVISION


def main():
    logging.disable(logging.CRITICAL)
    prior=Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0,str(prior/'urma-bench'/'ssh-deps'))
    clients=[]
    report={'revision':REVISION,'status':'FAIL','clock_transport':'mte','completed_cases':[],'authentication':[]}
    stage='prior_evidence'
    try:
        evidence=json.loads((ROOT/'case01-failure-evidence.json').read_text(encoding='utf-8'))
        assert evidence['revision']==REVISION and len(evidence['nodes'])==8
        for node in evidence['nodes']:
            assert node['rank_exits']==[1]*8 and not node['ranks_with_samples'] and not node['pass_ranks']
            assert all(e['message']==['FAIL 校准设备时钟 code=-6'] for e in node['errors'])
        stage='claim'
        with (ROOT/'mte-first16-attempt.json').open('x') as stream:
            json.dump({'revision':REVISION,'clock_transport':'mte','indices':[1,16]},stream)
        stage='connect'
        for node in range(8):
            report['connecting_node']=node
            clients.append(connect_recovery(node,report['authentication']))
        report.pop('connecting_node',None)
        stage='previous_execution_ended'
        # 只检查本任务二进制的遗留进程，不查询 NPU 空闲状态或干预其他任务。
        code='''import json,hashlib
from pathlib import Path
root=Path(REMOTE)
manifest=json.loads((root/'runtime-manifest.json').read_text())
assert manifest['revision']==REVISION
for name,digest in manifest['files'].items():
    assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
binary=str(root/'bench-build/urma_bench').encode()
found=[]
for p in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        args=p.read_bytes().split(b'\\0')
    except (FileNotFoundError,PermissionError,ProcessLookupError):
        continue
    if args and args[0]==binary:
        found.append(int(p.parent.name))
assert not found,'PRIOR_TASK_PROCESS_STILL_PRESENT'
print(json.dumps({'artifact_match':True,'prior_task_processes':len(found)}))
'''.replace('REMOTE',repr(REMOTE)).replace('REVISION',repr(REVISION))
        for node,client in enumerate(clients):
            remote(client,code,30)
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(30)
                sftp.put(str(Path(__file__).with_name('remote_case.py')),REMOTE+'/remote_case-mte.py')
        hosts=credentials()[0]
        for index in range(16):
            stage=f'case{index+1:02}'
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures=[pool.submit(case_run,node,client,hosts[0],index,'mte') for node,client in enumerate(clients)]
                rows=[f.result() for f in futures]
            (ROOT/f'case{index+1:02}-mte-all-nodes.json').write_text(json.dumps(rows))
            if not all(r['passed'] for r in rows):
                report['failed_case']={'index':index+1,'nodes':[{k:v for k,v in r.items() if k!='measurement'} for r in rows]}
                raise RuntimeError('CASE_FAILED')
            report['completed_cases'].append({'index':index+1,**rows[0]['measurement']})
            (ROOT/'mte-first16-progress.json').write_text(json.dumps(report))
        report['status']='PASS'
    except Exception as exc:
        report.update(stage=stage,error_type=type(exc).__name__)
    finally:
        for client in clients:
            client.close()
    (ROOT.parent/'first48-mte-first16.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    compact={k:v for k,v in report.items() if k!='completed_cases'}
    compact['completed_cases']=[{'index':r['index'],'case':r['case'],
        'gb_s_per_rank_p50':{p:s['p50'] for p,s in r['bandwidth_gb_s_per_rank'].items()},
        'slowest_rank_us_p50':r['slowest_rank_us']['p50']} for r in report['completed_cases']]
    print(json.dumps(compact),flush=True)
    return 0 if report['status']=='PASS' else 2


if __name__=='__main__':
    raise SystemExit(main())
