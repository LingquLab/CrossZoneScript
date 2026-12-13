"""E384剩余Combine单case窗口。最后一项BS32/T1验证计时器修复候选。"""
import argparse
import ast
import concurrent.futures
import contextlib
import hashlib
import json
from pathlib import Path
import sys
import time
import traceback

import run_urma_stage_performance as stage
from run_stage_capability_smokes import WORKER_SHA
from run_queued64_full import BASE_SHA
from inspect_failed_window import compact_node
from timer_store_drain_overlay import DISPATCH_TIMER_HEADER, DISPATCH_TIMER_SHA, inject_worker

TASK='pr3-pod2-e384-remaining-cases-20261214'
ORDER=[(32,0),(64,0),(256,0),(512,0),(1024,0),(64,1),(256,1),(512,1),(1024,1)]
CANDIDATE_HEADER_SHA = '7219a5eda9ac8e684dd073a8c7d9359d410b606f75695c40b0e018a73a0cc8f4'
DIAGNOSTIC_WORKER_SHA = 'ca0f6afd087064ea1e1542697f2f4927a564f33428858777dd53e6eb2998ae4b'


def read_failure(runs,output,active):
    source=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    remote=Path(__file__).with_name('inspect_failed_window_remote.py').read_text(encoding='utf-8')
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    hosts=['7.248.102.'+str(i) for i in range(65,69)]
    with DirectSSH(output/'failure-read-only-logs',HELPER) as ssh:
        def query(item):
            node,host=item
            values=dict(RUN_ID=active['run_id'],HOST=host,NODE=node,TARGET_MASTER=hosts[0],RESOURCE_CODE=payload['resource'])
            prefix=''.join(k+'='+repr(v)+'\n' for k,v in values.items())
            return ssh.run(host,remote_script(remote,prefix),'failure-'+str(node),timeout=75)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(query,enumerate(hosts)))
    (output/'failed-case-evidence.json').write_text(json.dumps(nodes,indent=2)+'\n',encoding='utf-8')
    safe=all(n.get('status')=='queried' and n.get('resource',{}).get('all_idle') is True and
        n.get('resource',{}).get('controller_pids')==[] and n.get('resource',{}).get('controller_scan_uncertain') is False and
        n.get('device_processes')==[] and n.get('target_named_processes_and_descendants')==[] and n.get('process_scan_uncertain') is False and
        n.get('configuration',{}).get('candidate')==stage.CANDIDATE and
        n.get('configuration',{}).get('worker_sha256')==active['worker_sha256'] for n in nodes)
    return nodes,safe


def verified_timer_fix(runs, output, window):
    from run_e384_combine_timer_diagnostic import read_node_evidence

    active = json.loads((output/'combine/active-window.json').read_text(encoding='utf-8'))
    assert active['control'] == window['control_dir'] and active['worker_sha256'] == window['worker_sha256']
    nodes = read_node_evidence(runs, output, active)
    return all(verify_candidate_node(node, index) for index, node in enumerate(nodes)) and len(nodes) == 4


def verify_candidate_node(node, index):
    rows = node.get('timer_overlay_records', [])
    result = node.get('node_result', {})
    if (node.get('host'), result.get('status'), result.get('ranks_verified'), result.get('cases_verified')) != (
        '7.248.102.' + str(65 + index), 'PASS', 8, 1
    ) or result.get('cleanup_confirmed') is not True:
        return False
    if sorted(row['rank'] for row in rows) != list(range(8*index, 8*index+8)):
        return False
    return all(
        row['base_header_sha256'] == DISPATCH_TIMER_SHA and row['timer_header'] == DISPATCH_TIMER_HEADER
        and row['overlay_header_sha256'] == CANDIDATE_HEADER_SHA and row['skip_open_end_clear'] is True
        and row['installed_header_unchanged'] is True for row in rows
    )


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='JSON case_index=1～10。前9项沿用718基线，第10项BS32/T1在私有头文件中验证已通过诊断的最小改动。stop_at_epoch可指定绝对截止时间。固定URMA6/C1/at-first，10预热30正式、Host最多600秒。')
    args=p.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert {'case_index'} <= config.keys() <= {'case_index','stop_at_epoch'}
    index=config['case_index'];assert type(index) is int and 1<=index<=len(ORDER)+1
    timer_fix = index == len(ORDER)+1
    bs,timer=(32,1) if timer_fix else ORDER[index-1]
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    assert output.parent.name==str(index) and output.parent.parent.name==TASK
    identity=json.loads((runs/'pr3-pod2-e384-overlay-identity-20261214/1/execution/overlay-identity-evidence.json').read_text(encoding='utf-8'))
    assert identity['installed_headers_unchanged'] and identity['overlay_identity_verified'] and identity['overlay_rank_records']==32
    if index>1:
        previous=json.loads((runs/TASK/str(index-1)/'execution/e384-case-summary.json').read_text(encoding='utf-8'))
        assert previous['safe_to_continue'] is True,'前窗资源/归属未核清，不启动后续case'
    expected_worker = WORKER_SHA
    if timer_fix:
        proof = json.loads((runs/'pr3-pod2-e384-combine-timer-diagnostic-20261214/8/execution/e384-combine-diagnostic-summary.json').read_text(encoding='utf-8'))
        assert proof['workload_status'] == 'PASS' and proof['window']['cleanup_confirmed'] is True
        assert proof['skip_open_end_clear'] is True and proof['timer_end_witness'] is False
        assert proof['overlay_header_sha256'] == [CANDIDATE_HEADER_SHA]
        assert proof['overlay_base_matches'] is True and proof['overlay_observed_ranks'] == list(range(32))
        assert proof['window']['worker_sha256'] == DIAGNOSTIC_WORKER_SHA
        source = Path(__file__).with_name('pod2_stage_capability_worker.py').read_text(encoding='utf-8')
        assert hashlib.sha256(source.encode()).hexdigest() == WORKER_SHA
        expected_worker = hashlib.sha256(inject_worker(source, skip_open_end_clear=True).encode()).hexdigest()
    local_deadline = int(time.time()) + 1800
    stop_at = config.get('stop_at_epoch', local_deadline)
    assert type(stop_at) is int
    launch_deadline = min(stop_at, local_deadline)
    state=output/'e384-case-state.json'
    report=dict(status='PASS',purpose='单case执行与有界终态证据；以workload_status判断实际结果',
        case_index=index,bs=bs,timer=timer,num_experts=384,world_size=32,op_mode='combine',transport='urma6',
        deferred_case=dict(bs=32,timer=1),experimental_overlay=timer_fix,candidate=stage.CANDIDATE,worker_sha256=expected_worker)
    if time.time() + 360 >= launch_deadline:
        report.update(workload_status='STOPPED_AT_CUTOFF',npu_workloads_started=False,safe_to_continue=False)
        save_terminal(output, state, report)
        return
    state.write_text(json.dumps(dict(stage='RUNNING_OR_WAITING_FOR_ADMISSION',num_experts=384,batches=[bs],timers=[timer]))+'\n',encoding='utf-8')
    params=output/'window-args.json';params.write_text(json.dumps(dict(op_mode='combine',batches=[bs],timers=[timer],window_seconds=600,
        launch_deadline_epoch=launch_deadline,verify_prelaunch_resources=True,skip_open_end_clear=timer_fix))+'\n',encoding='utf-8')
    original=sys.argv;error=None
    try:
        sys.argv=[stage.__file__,'--args-file',str(params)]
        with (output/'stage-wrapper.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):stage.main()
    except BaseException as caught:
        error=dict(error=type(caught).__name__,detail=str(caught)[:400])
        (output/'stage-exception.log').write_text(traceback.format_exc(),encoding='utf-8')
    finally:sys.argv=original
    if error is None:
        window=json.loads((output/'stage-performance-summary.json').read_text(encoding='utf-8'))
        assert window['cleanup_confirmed'] is True and len(window['cases'])==1 and window['worker_sha256']==expected_worker
        assert (window['cases'][0]['bs'],window['cases'][0]['timer'])==(bs,timer)
        report.update(workload_status='PASS',npu_workloads_started=True,safe_to_continue=True,window=window)
        if timer_fix:
            assert window['combine_timer_diagnostic'] is False and window['skip_open_end_clear'] is True
            try:
                identity_ok = verified_timer_fix(runs, output, window)
            except Exception:
                identity_ok = False
                (output/'overlay-verification.log').write_text(traceback.format_exc(), encoding='utf-8')
            if identity_ok:
                report.update(formal_performance_eligible=True,overlay_identity_verified=True,
                    overlay_header_sha256=CANDIDATE_HEADER_SHA,overlay_base_header_sha256=DISPATCH_TIMER_SHA,
                    overlay_rank_count=32,timer_end_witness=False)
            else:
                report.update(workload_status='FAIL',safe_to_continue=False,formal_performance_eligible=False,
                    failure=dict(error='OverlayIdentityUnverified',detail='缺少四节点32个rank的候选头文件及清理证据'))
    else:
        report.update(workload_status='FAIL',npu_workloads_started=None,safe_to_continue=False,failure=error)
        active_path=output/'combine/active-window.json'
        if active_path.exists():
            active=json.loads(active_path.read_text(encoding='utf-8'))
            assert active['candidate']==stage.CANDIDATE and active['worker_sha256']==expected_worker
            assert active['timer_order']==[timer] and active['batches']==[bs]
            nodes,safe=read_failure(runs,output,active)
            report.update(run_id=active['run_id'],safe_to_continue=safe,nodes=[compact_node(n) for n in nodes])
            if any(n.get('result.json',{}).get('npu_workloads_started') is True for n in nodes):report['npu_workloads_started']=True
        else:report['npu_workloads_started']=False
    save_terminal(output, state, report)


def save_terminal(output, state, report):
    state.write_text(json.dumps(dict(stage='CASE_TERMINAL',workload_status=report['workload_status'],num_experts=384,batches=[report['bs']],timers=[report['timer']]))+'\n',encoding='utf-8')
    (output/'e384-case-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    assert len(json.dumps(report).encode())<50000
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
