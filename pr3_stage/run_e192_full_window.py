"""执行一个E192 full窗口；逐窗停止核验，四窗完成后另行合并ABBA。"""
import argparse
import ast
import contextlib
import hashlib
import json
from pathlib import Path
import sys
import time

from run_queued64_full import BASE_SHA,CANDIDATE
from run_urma_stage_performance import check_prelaunch_resources

FULL_SHA='6dfe1edaba26b46ddb12fbfbe07854fcca5d09a0902c3f00c65375f1f10f48b5'
BATCHES=[32,64,128,256,512,1024]
ORDER=[('native','A1'),('tilexr','B1'),('tilexr','B2'),('native','A2')]
CURRENT_WHEEL='72d1d44a36522a2a115386644c90f4f99a50f17f6554eba6e2643f4d1a6266b5'
READY_TASK='pr3-pod2-e192-current-ready-20261213/1/execution'
READY_SHA='8963e193bc95f457fd1b2b6d84f1d08c4411488f6a5071a24c8be4a804e2dc78'
CONTROLLER_SHA='2df49b1b665ed7a41477a0a3bc23f3e269825a47e58a9bb2425c29db4aeb48ec'


def validate_full_identity(namespace):
    assert namespace.get('HOSTS')==['7.248.102.'+str(i) for i in range(65,69)],'full controller host scope changed; no NPU launch'
    assert namespace.get('CANDIDATE')==CANDIDATE,'full controller candidate differs from pinned718; no host commands'
    assert namespace.get('WHEEL')==CURRENT_WHEEL,'full controller wheel differs from pinned72d; no host commands'


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式JSON：backend默认native，trial默认A1，transport默认mte，可选urma6/urma6p2；window_seconds默认1800、600～1800；preflight_only默认false；reference_iteration默认null，B1/B2/A2须引用同profile已通过Native A1；prerequisite_stage_iteration默认4，可选4/no-combine或5/no-dispatch，实际启动前须对应整组PASS/cleanup。固定65–68/E192/full六BS/T0,T1/C1/at-first/phase0；仅一窗，失败不重试。CPU预检不等待或访问设备。')
    args=p.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(config)<=set(('backend','trial','transport','window_seconds','preflight_only','reference_iteration','prerequisite_stage_iteration'))
    backend=config.get('backend','native');trial=config.get('trial','A1');transport=config.get('transport','mte');seconds=config.get('window_seconds',1800)
    assert (backend,trial) in ORDER and transport in ('mte','urma6','urma6p2')
    assert type(seconds) is int and 600<=seconds<=1800
    prerequisite=config.get('prerequisite_stage_iteration',4)
    assert type(prerequisite) is int and prerequisite in (4,5)
    prerequisite_mode={4:'no-combine',5:'no-dispatch'}[prerequisite]
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    recovery=runs/'pr3-pod2-e192-full-failure-evidence-20261213/3/execution'
    readiness=runs/READY_TASK
    assets=readiness/'corrected-assets'
    proof=json.loads((assets/'e192-full-assets-proof.json').read_text(encoding='utf-8'))
    assert proof['status']=='PASS' and proof['full_order_supported'] and proof['npu_workloads_started'] is False
    assert proof['candidate']==CANDIDATE and proof['wheel_sha256']==CURRENT_WHEEL and proof['identity_replacements']==2
    assert proof['semantic_ready_gate_passed_before_any_host_call'] is True and proof['ready_wheel_checks']==1
    ready_path=runs/READY_TASK/'current-ready.json'
    assert proof['ready_snapshot']=='runs/'+READY_TASK+'/current-ready.json'
    assert hashlib.sha256(ready_path.read_bytes()).hexdigest()==proof['ready_snapshot_sha256']==READY_SHA
    ready=json.loads(ready_path.read_text(encoding='utf-8'))
    assert [n['host'] for n in ready]==['7.248.102.'+str(i) for i in range(65,69)]
    assert all(n['status']=='ready' and n['candidate']==CANDIDATE and n['wheel_sha256']==CURRENT_WHEEL for n in ready)
    readiness_proof=json.loads((readiness/'current-ready-proof.json').read_text(encoding='utf-8'))
    assert readiness_proof['status']=='PASS' and readiness_proof['npu_workloads_started'] is False
    assert readiness_proof['semantic_ready_gate_passed_before_any_host_call'] is True
    assert readiness_proof['failed_second_attempt_no_active_window'] is True
    payload=json.loads((assets/'payload_full_e192.json').read_text(encoding='utf-8'))
    controller=(assets/'controller_full_e192.py').read_text(encoding='utf-8')
    assert hashlib.sha256(payload['worker'].encode()).hexdigest()==proof['worker_sha256']==FULL_SHA
    assert hashlib.sha256(payload['host'].encode()).hexdigest()==proof['host_sha256']=='0d150ded4f216d4197b5053ffc4f802a05a570963e6d923e49f275eb67e65e58'
    assert hashlib.sha256(controller.encode()).hexdigest()==proof['controller_sha256']==CONTROLLER_SHA
    original=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(original.encode()).hexdigest()==BASE_SHA
    tree=ast.parse(original)
    requested=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='REQUESTED' for t in n.targets))
    sdk=proof['sdk']
    requested.update(backend=backend,trial=trial,transport=transport,batches=BATCHES,hosts=['7.248.102.'+str(i) for i in range(65,69)],
        num_experts=192,model_variant='e192',dispatch_urma_write=False,phase_trace=False,
        window_seconds=seconds,deadline_epoch=int(time.time())+seconds+600,
        **{k:sdk[k] for k in ('sdk_commit','sdk_library_sha256','test_source_commit','host_publish_dir')})
    snapshot=runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64';sys.path.insert(0,str(snapshot))
    phase=output/'window';phase.mkdir()
    namespace=dict(__name__='e192_full_window',__file__=str(phase/'script.py'),REQUESTED=requested,PAYLOAD=payload)
    exec(compile(controller,'e192-full-window-controller','exec'),namespace)
    hosts=['7.248.102.'+str(i) for i in range(65,69)]
    validate_full_identity(namespace)
    reference=None
    iteration=config.get('reference_iteration')
    if trial!='A1' and not config.get('preflight_only',False):
        assert type(iteration) is int and iteration>0
        reference=json.loads((runs/f'pr3-pod2-e192-full-window-20261213/{iteration}/execution/e192-full-window-summary.json').read_text(encoding='utf-8'))
        assert reference['status']=='PASS' and reference['backend']=='native' and reference['trial']=='A1'
        assert reference['num_experts']==192 and reference['transport']==transport and reference['cleanup_confirmed']
        assert reference['batches']==BATCHES and reference['worker_sha256']==FULL_SHA
    plan=dict(world_size=32,num_experts=192,experts_per_rank=6,op_mode='full',backend=backend,trial=trial,transport=transport,
        batches=BATCHES,timer_order=[1,0] if trial in ('B2','A2') else [0,1],clock=1,align_mode='at-first',phase_trace=False,
        warmups=10,iterations=30,candidate=CANDIDATE,wheel_sha256=namespace['WHEEL'],
        actual_controller_candidate=namespace['CANDIDATE'],worker_sha256=FULL_SHA,window_seconds=seconds,
        ready_snapshot=proof['ready_snapshot'],ready_snapshot_sha256=READY_SHA,controller_sha256=CONTROLLER_SHA,
        reference_iteration=iteration,prerequisite_stage_iteration=prerequisite,full_order=proof['full_order'],formal_abba_completed=False)
    (output/'e192-full-plan.json').write_text(json.dumps(plan,indent=2)+'\n',encoding='utf-8')
    summary_keys=sorted({k.arg for n in ast.walk(ast.parse(controller)) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='dict' for k in n.keywords if k.arg})
    if config.get('preflight_only',False):
        print(json.dumps(dict(status='PASS',purpose='E192 full window runner CPU preflight only',npu_workloads_started=False,
            host_commands_run=False,plan=plan,controller_summary_fields=summary_keys,
            raw_samples_aggregation='另用e192_full_records合并每侧两窗原始采样，不平均分位数')),flush=True)
        return
    failed=json.loads((recovery/'evidence/failed-window-evidence.json').read_text(encoding='utf-8'))
    assert failed['window_identity']['run_id']=='ep32-e192-perf-full-mte-A1-a2ab6a8ad5'
    assert failed['window_identity']['candidate']=='6eecf7c3b0dbc57b4468be31de391053ed5d8201'
    assert len(failed['nodes'])==4
    for node in failed['nodes']:
        assert node['resource']['all_idle'] is True and not node['resource']['controller_pids'] and not node['resource']['controller_scan_uncertain']
        assert not node['process_scan_uncertain'] and not node['target_named_processes_and_descendants']
        assert not node['device_processes'] and not node['cases'] and node['final_cleanup_records']==0
        assert 'worker.log' not in node['files'] and 'result.json' not in node['files']
    assert failed['nodes'][0]['shared_prelaunch_markers']['ready_count']==0
    second=runs/'pr3-pod2-e192-full-window-20261213/2/execution'
    second_state=json.loads((second/'e192-full-state.json').read_text(encoding='utf-8'))
    assert second_state['stage']=='STOPPED_WITHOUT_VERIFIED_PASS' and second_state['active_window_exists'] is False
    assert not (second/'window/active-window.json').exists() and not (second/'window/full-window-summary.json').exists()
    current=json.loads((runs/f'pr3-pod2-e192-stage-pair-20261213/{prerequisite}/execution/e192-stage-pair-summary.json').read_text(encoding='utf-8'))
    assert current['status']=='PASS' and current['cleanup_confirmed'] and current['num_experts']==192 and current['paired_timer_cases']==12
    assert current['op_mode']==prerequisite_mode and current['transport']=='mte' and current['batches']==BATCHES
    check_prelaunch_resources(payload,output)
    status_path=output/'e192-full-state.json'
    status_path.write_text(json.dumps(dict(stage='STARTING_WINDOW',plan=plan,npu_launch_confirmed=None))+'\n',encoding='utf-8')
    try:
        with (phase/'coordinator.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):namespace['main']()
        window=json.loads((phase/'full-window-summary.json').read_text(encoding='utf-8'))
        assert window['status']=='PASS' and window['world_size']==32 and window['candidate']==CANDIDATE
        assert window['worker_sha256']==FULL_SHA and len(window['cases'])==12
        active=json.loads((phase/'active-window.json').read_text(encoding='utf-8'))
        assert active['hosts']==hosts and active['num_experts']==192
        assert active['candidate']==CANDIDATE and active['wheel_sha256']==CURRENT_WHEEL
        assert active['timer_order']==plan['timer_order']
        expected=list(reversed(BATCHES)) if trial in ('B2','A2') else BATCHES
        assert [row['tokens'] for row in active['plan']]==expected
        from direct_ssh import DirectSSH
        from session_ssh import HELPER
        from deploy_four_direct import remote_script
        utility=Path(__file__).with_name('e192_full_records.py').read_text(encoding='utf-8')
        operation=utility+"\nrecords,digest=load_window_records(WINDOW,BATCHES,WORKER_SOURCE)\nprint(json.dumps(dict(status='PASS',output_hashes_sha256=digest,records_verified=len(records),cleanup_confirmed=True,num_experts=192,npu_workloads_started=False)))\n"
        with DirectSSH(output/'verify-output-logs',HELPER) as ssh:
            checked=ssh.run(hosts[0],remote_script(operation,'WINDOW='+repr(window)+'\nBATCHES='+repr(BATCHES)+'\nWORKER_SOURCE='+repr(payload['worker'])+'\n'),'verify-full192',timeout=120)
        assert checked.get('status')=='PASS' and checked['records_verified']==384,checked
        if reference:assert checked['output_hashes_sha256']==reference['output_hashes_sha256'],'E192 full output fingerprints disagree with Native A1'
        report=dict(window);report.update(plan,cleanup_confirmed=True,npu_workloads_started=True,
            output_hashes_sha256=checked['output_hashes_sha256'],output_records_verified=384,host_model_assertions_all_ranks=True,
            reference_a1_match=True if reference else None,paired_performance_eligible=False,
            scope='仅本窗12项；正式ABBA须四窗均通过并从原始采样合并每侧60轮后验收')
        (output/'e192-full-window-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        status_path.write_text(json.dumps(dict(stage='WINDOW_PASS_VERIFIED',trial=trial,cleanup_confirmed=True))+'\n',encoding='utf-8')
        print(json.dumps(report),flush=True)
    except BaseException:
        status_path.write_text(json.dumps(dict(stage='STOPPED_WITHOUT_VERIFIED_PASS',trial=trial,
            active_window_exists=(phase/'active-window.json').exists(),note='保留原窗口终态与首错，不自动重跑或接续依赖窗'))+'\n',encoding='utf-8')
        raise


if __name__=='__main__':main()
