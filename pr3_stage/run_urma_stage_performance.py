"""恢复32p六口URMA阶段性能补测；显式模式和批次，复用已通过的BS128及部分BS1024。"""
import argparse
import concurrent.futures
import contextlib
import hashlib
import json
from pathlib import Path
import time

from run_stage_capability_smokes import CANDIDATE,TEMPLATE_SHA,WORKER_SHA
from run_sized_dispatch_stage import adapt_host
from run_full_statistics_diagnostic import SDK_COMMIT,SDK_LIBRARY_SHA
from bootstrap_ports import adapt_controller as safe_bootstrap_controller

STAGES={'dispatch':['dispatch'],'no-combine':['dispatch','gmm'],
    'no-dispatch':['gmm','combine'],'no-dispatch-combine':['gmm'],
    'combine':['combine'],'dispatch-combine':['dispatch','combine']}


def adapt_timer_subset(controller,host,timers):
    assert isinstance(timers,list) and timers and len(set(timers))==len(timers)
    assert all(type(t) is int and t in (0,1) for t in timers)
    if timers==[0,1]:return controller,host
    marker='timer_order=[1,0] if reverse else [0,1]'
    assert controller.count(marker)==1
    controller=controller.replace(marker,"timer_order=list(requested['timers'])")
    marker="len(config['plan'])*2"
    assert controller.count(marker)==2
    controller=controller.replace(marker,"len(config['plan'])*len(config['timer_order'])")
    marker="len(CONFIG['plan'])*2"
    assert host.count(marker)==1
    host=host.replace(marker,"len(CONFIG['plan'])*len(CONFIG['timer_order'])")
    return controller,host


def add_prelaunch_diagnostics(host):
    marker="        before=helpers.occupancy()\n        assert all(v=='idle' for v in before.values())"
    replacement="""        before=helpers.occupancy()
        write(local/'prelaunch-resource.json',dict(snapshot=snapshot,occupancy=before,npu_workloads_started=False))
        assert all(v=='idle' for v in before.values()),'prelaunch occupancy check failed: '+json.dumps(before,sort_keys=True)"""
    assert host.count(marker)==1
    return host.replace(marker,replacement)


def check_prelaunch_resources(payload,output):
    """只读运行原有两套占用检查；不初始化通信域或执行NPU算子。"""
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    code='''import datetime,json,types
resources=types.ModuleType('resources');exec(compile(RESOURCE,'resource-probe','exec'),resources.__dict__)
helpers=types.ModuleType('helpers');exec(compile(COMMON,'occupancy-probe','exec'),helpers.__dict__)
snapshot=resources.snapshot();before=helpers.occupancy()
print(json.dumps(dict(snapshot=snapshot,secondary_occupancy=before,npu_workloads_started=False,observed_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())),flush=True)
'''
    prelude='RESOURCE='+repr(payload['resource'])+'\nCOMMON='+repr(payload['common'])+'\n'
    with DirectSSH(output/'prelaunch-resource-logs',HELPER) as ssh:
        def query(host):return ssh.run(host,remote_script(code,prelude),'prelaunch-'+host.rsplit('.',1)[1],timeout=45)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            nodes=list(pool.map(query,['7.248.102.'+str(i) for i in range(65,69)]))
    (output/'prelaunch-resource-proof.json').write_text(json.dumps(dict(nodes=nodes),indent=2)+'\n',encoding='utf-8')
    assert len(nodes)==4 and all(n.get('status')=='queried' for n in nodes),nodes
    assert all(n['snapshot']['all_idle'] and not n['snapshot']['controller_pids'] and not n['snapshot']['controller_scan_uncertain'] for n in nodes),nodes
    assert all(all(s=='idle' for s in n['secondary_occupancy'].values()) for n in nodes),nodes
    return nodes


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='显式JSON：op_mode/batches/launch_deadline_epoch必填；timers默认[0,1]，可显式[0]或[1]隔离单case；window_seconds默认1200，范围300～1200；preflight_only/collect_saved/verify_prelaunch_resources默认false；combine_timer_diagnostic默认false，仅E384/combine/BS32，异常保存原值且不放宽校验，Host最多300秒；timer_store_drain_probe默认false，须显式同时开启diagnostic，在任务私有package和JIT缓存测试timer DDR写回屏障；不改安装包。URMA6/C1/phase关闭。')
    args=parser.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    mode=config['op_mode'];assert mode in STAGES
    diagnostic=config.get('combine_timer_diagnostic',False);assert type(diagnostic) is bool
    store_probe=config.get('timer_store_drain_probe',False);assert type(store_probe) is bool and (not store_probe or diagnostic)
    trace_lanes = config.get('capture_trace_lanes', False)
    assert type(trace_lanes) is bool and (not trace_lanes or (diagnostic and not store_probe))
    witness = config.get('timer_end_witness', False)
    assert type(witness) is bool and (not witness or trace_lanes)
    skip_open_end_clear = config.get('skip_open_end_clear', False)
    assert type(skip_open_end_clear) is bool
    timers=config.get('timers',[0,1])
    assert isinstance(timers,list) and timers and len(set(timers))==len(timers) and all(type(t) is int and t in (0,1) for t in timers)
    window_seconds=config.get('window_seconds',1200);assert type(window_seconds) is int and 300<=window_seconds<=1200
    batches=config['batches'];assert batches and len(set(batches))==len(batches)
    assert all(type(bs) is int and bs in (32,64,256,512,1024) for bs in batches)
    if diagnostic:assert mode=='combine' and batches==[32] and timers==([1] if trace_lanes else [0,1])
    if skip_open_end_clear:
        assert not store_probe and mode == 'combine' and batches == [32] and timers == [1]
    if mode=='dispatch-combine':assert 1024 not in batches,'passed BS1024 reused separately'
    deadline=config['launch_deadline_epoch'];assert type(deadline) is int and time.time()+360<deadline<=time.time()+3600
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    proof=json.loads((runs/'pr3-pod2-raw-urma-phase-capability-20261213/1/execution/raw-phase-capability-summary.json').read_text(encoding='utf-8'))
    assert proof['status']=='PASS' and proof['cleanup_confirmed'] and proof['candidate']==CANDIDATE
    source=(runs/'pr3-pod2-dispatch-mte-pair-20261213/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==TEMPLATE_SHA
    worker=Path(__file__).with_name('pod2_stage_capability_worker.py').read_text(encoding='utf-8')
    assert hashlib.sha256(worker.encode()).hexdigest()==WORKER_SHA
    marker="mode='dispatch';transport='mte';stages=['dispatch']";assert source.count(marker)==1
    prefix=source[:source.index(marker)].replace("PAYLOAD['worker']=STAGE_WORKER","STAGE_WORKER=NEW_WORKER\nPAYLOAD['worker']=STAGE_WORKER")
    setup=dict(__name__='resumed_stage_setup',__file__=str(output/'setup.py'),NEW_WORKER=worker)
    exec(compile(prefix,'verified-stage-setup','exec'),setup)
    sdk=setup['sdk'];assert sdk['sdk_commit']==SDK_COMMIT and sdk['sdk_library_sha256']==SDK_LIBRARY_SHA
    layout=json.loads((runs/'pr3-pod2-dispatch-layout-capacity-20261213/1/execution/layout-capacity.json').read_text(encoding='utf-8'))
    entry=next(r for r in layout['rows'] if r['world_size']==32 and r['capacity']==1024 and r['dispatch'])
    workspace=entry['registration_required_bytes']-(4<<20)
    payload=setup['PAYLOAD']
    if diagnostic:
        from combine_timer_failure_capture import inject_worker
        payload['worker']=inject_worker(payload['worker'], trace_lanes=trace_lanes, witness=witness)
    if store_probe or witness or skip_open_end_clear:
        from timer_store_drain_overlay import inject_worker
        payload['worker']=inject_worker(payload['worker'], witness=witness, skip_open_end_clear=skip_open_end_clear)
    actual_worker_sha=hashlib.sha256(payload['worker'].encode()).hexdigest()
    payload['host']=add_prelaunch_diagnostics(adapt_host(payload['host'],sdk))
    assert payload['host'].count('seconds=min(600,')==1
    payload['host']=payload['host'].replace('seconds=min(600,','seconds=min(300,' if diagnostic else f'seconds=min({window_seconds},')
    controller=safe_bootstrap_controller(setup['controller'],12)
    controller,payload['host']=adapt_timer_subset(controller,payload['host'],timers)
    compile(payload['host'],'resumed-stage-host','exec');compile(controller,'resumed-stage-controller','exec')
    resource_proof=check_prelaunch_resources(payload,output) if config.get('verify_prelaunch_resources',False) else None
    if config.get('collect_saved',False):
        from collect_saved_stage_performance import collect
        collected=collect(output)
        assert len(collected['cases'])==20
    if config.get('preflight_only',False):
        print(json.dumps(dict(status='PASS',purpose='resumed32p-stage-performance-preflight',op_mode=mode,
            batches=batches,transport='urma6',worker_sha256=actual_worker_sha,combine_timer_diagnostic=diagnostic,host_adaptation='PASS',controller_adaptation='PASS',
            launch_deadline_epoch=deadline,bootstrap_port_policy='outside-client-ephemeral-range',
            timers=timers,npu_workloads_started=False,host_commands_run=bool(config.get('collect_saved',False) or resource_proof),
            npu_host_runner_started=False,
            prelaunch_resources=resource_proof,
            saved_performance=collected if config.get('collect_saved',False) else None)),flush=True)
        return
    phase=output/mode;phase.mkdir()
    requested=dict(backend='tilexr',transport='urma6',trial='R1',mode=mode,stages=STAGES[mode],
        dispatch_urma_write=True,phase_trace=False,batches=batches,timers=timers,deadline_epoch=deadline,expected_workspace=workspace,
        **{k:sdk[k] for k in ('sdk_commit','sdk_library_sha256','test_source_commit','host_publish_dir')})
    (output/'phase-status.json').write_text(json.dumps(dict(stage='running',mode=mode,batches=batches))+'\n',encoding='utf-8')
    namespace=dict(__name__='resumed_stage_window',__file__=str(phase/'script.py'),PAYLOAD=payload,REQUESTED=requested)
    exec(compile(controller,'resumed-stage-controller','exec'),namespace)
    with (phase/'coordinator.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):namespace['main']()
    window=json.loads((phase/'mode-window-summary.json').read_text(encoding='utf-8'))
    assert window['status']=='PASS' and len(window['cases'])==len(batches)*len(timers)
    assert {(c['bs'],c['timer']) for c in window['cases']}=={(b,t) for b in batches for t in timers}
    assert window['candidate']==CANDIDATE and window['worker_sha256']==actual_worker_sha
    nodes=json.loads((phase/'nodes.json').read_text(encoding='utf-8'))['nodes']
    assert len(nodes)==4 and all(n['status']=='PASS' and n['exit_code']==0 and n['cleanup_confirmed'] for n in nodes)
    assert all(all(v=='idle' for v in n['occupancy_after'].values()) for n in nodes)
    report=dict(status='PASS',world_size=32,op_mode=mode,transport='urma6',dispatch_urma_write=True,
        batches=batches,timers=timers,clock=1,align_mode='at-first',phase_trace=False,candidate=CANDIDATE,
        sdk_commit=SDK_COMMIT,worker_sha256=actual_worker_sha,control_dir=window['control_dir'],cases=window['cases'],
        combine_timer_diagnostic=diagnostic,num_experts=384,
        timer_store_drain_probe=store_probe,skip_open_end_clear=skip_open_end_clear,
        cleanup_confirmed=True,formal_abba_completed=False,root_cause_closed=False,
        scope='仅显式新批次单窗30轮；BS128和已通过dispatch-combine BS1024另行只读复用，不是ABBA')
    (output/'stage-performance-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    (output/'phase-status.json').write_text(json.dumps(report)+'\n',encoding='utf-8');print(json.dumps(report),flush=True)


if __name__=='__main__':main()
