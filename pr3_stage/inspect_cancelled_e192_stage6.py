"""只读核验已取消的E192 Dispatch+Combine任务边界，禁止恢复该模式。"""
import argparse
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import sys

from inspect_failed_window import compact_node
from run_queued64_full import BASE_SHA,CANDIDATE
from run_e192_stage_pair import STAGE_SHA


def read(path):
    if not path.exists():return None
    assert path.stat().st_size<4*1024*1024
    return json.loads(path.read_text(encoding='utf-8'))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；固定stage-pair/6取消后的A1/B1元数据和65–68日志/进程/cleanup/资源只读取证；无active时只查占用。不启动NPU、不终止进程、不恢复已取消模式。')
    args=p.parse_args();assert read(args.args_file)=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    execution=runs/'pr3-pod2-e192-stage-pair-20261213/6/execution'
    phases=[];hosts=['7.248.102.'+str(i) for i in range(65,69)]
    for trial,backend in [('A1','native'),('B1','tilexr')]:
        phase=execution/trial;active=read(phase/'active-window.json')
        if active is not None:
            assert active['hosts']==hosts and active['candidate']==CANDIDATE and active['worker_sha256']==STAGE_SHA
            assert active['num_experts']==192 and active['backend']==backend and active['transport']=='mte' and active['trial']==trial
            assert re.fullmatch('ep32-e192-perf-dispatch-combine-mte-'+trial+'-[0-9a-f]{10}',active['run_id'])
        phases.append(dict(trial=trial,active=active,saved_summary=read(phase/'mode-window-summary.json'),saved_nodes=read(phase/'nodes.json')))
    base=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(base.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(base).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    remote=Path(__file__).with_name('inspect_failed_window_remote.py').read_text(encoding='utf-8')
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    with DirectSSH(output/'read-only-logs',HELPER) as ssh:
        for phase in phases:
            if phase['active'] is None:continue
            def query(item):
                node,host=item;fields=dict(RUN_ID=phase['active']['run_id'],HOST=host,NODE=node,TARGET_MASTER=hosts[0],RESOURCE_CODE=payload['resource'])
                return ssh.run(host,remote_script(remote,''.join(k+'='+repr(v)+'\n' for k,v in fields.items())),phase['trial']+'-'+str(node),timeout=75)
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:phase['nodes']=list(pool.map(query,enumerate(hosts)))
            assert all(n.get('status')=='queried' for n in phase['nodes'])
        if not any(p['active'] for p in phases):
            probe="import json,types\nr=types.ModuleType('resources');exec(compile(RESOURCE_CODE,'resource','exec'),r.__dict__)\nprint(json.dumps(dict(status='queried',resource=r.snapshot(),npu_workloads_started=False)),flush=True)\n"
            def query_idle(host):return ssh.run(host,remote_script(probe,'RESOURCE_CODE='+repr(payload['resource'])+'\n'),'no-window-'+host.rsplit('.',1)[1],timeout=45)
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:idle=list(pool.map(query_idle,hosts))
            assert all(n.get('status')=='queried' for n in idle)
        else:idle=[]
    report=dict(status='PASS',purpose='cancelled E192 stage6 evidence only; not workload PASS',npu_workloads_started=False,
        cancelled_task='pr3-pod2-e192-stage-pair-20261213/6',wrapper_state=read(execution/'e192-stage-state.json'),
        no_active_window_found=not any(p['active'] for p in phases),phases=phases,no_window_resource_probes=idle,
        cancelled_mode_will_not_resume=True,next_scope='E192 GMM MTE already complete12/12; returnE384 only after effects reviewed')
    (output/'cancelled-stage6-evidence.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    compact=dict(report);compact['phases']=[]
    for phase in phases:
        active=phase['active'];summary=phase['saved_summary']
        compact['phases'].append(dict(trial=phase['trial'],active={k:active[k] for k in ('run_id','control','backend','transport','trial','candidate','worker_sha256','num_experts')} if active else None,
            saved_summary={k:summary[k] for k in ('status','candidate','worker_sha256','backend','trial','transport','cleanup_confirmed') if k in summary} if summary else None,
            saved_summary_cases=len(summary.get('cases',[])) if summary else 0,
            nodes=[compact_node(n) for n in phase.get('nodes',[])]))
    assert len(json.dumps(compact).encode())<45000
    print(json.dumps(compact),flush=True)


if __name__=='__main__':main()
