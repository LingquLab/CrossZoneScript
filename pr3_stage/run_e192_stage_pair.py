"""优先执行32p/E192独立阶段配对，保留每窗参考与cleanup；不复用E384数据。"""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import sys
import time

from bootstrap_ports import adapt_controller as safe_bootstrap_controller
from run_stage_capability_smokes import CANDIDATE
from run_urma_stage_performance import STAGES,add_prelaunch_diagnostics,check_prelaunch_resources

STAGE_SHA='b848de4e33cffec52497b7c64b0be4a0d50a258dd92a393a85f6ff76536d8067'


def change(text,old,new):
    assert text.count(old)==1,'E192 adaptation marker unavailable: '+old
    return text.replace(old,new)


def adapt_host(host,sdk):
    for old,new in [
        ("'--tilexr-source','/opt/pr3/TileXR/source'","'--tilexr-source',"+repr(sdk['sdk_source'])),
        ("'--tilexr-install','/opt/pr3/TileXR/install'","'--tilexr-install',"+repr(sdk['sdk_install'])),
        ("'cd /opt/pr3; '",repr('export LD_LIBRARY_PATH='+sdk['sdk_install']+'/lib64:"$LD_LIBRARY_PATH"; cd /opt/pr3; ')),
        ('seconds=min(1500,','seconds=min(900,')]:
        host=change(host,old,new)
    marker="    (local/'worker.py').write_text(WORKER_CODE)"
    host=change(host,marker,"    library=Path(CONFIG['host_publish_dir'])/'sdk-install/lib64/libtile-comm.so'\n    assert hashlib.sha256(library.read_bytes()).hexdigest()==CONFIG['sdk_library_sha256']\n"+marker)
    marker="        if CONFIG.get('dispatch_urma_write'):args.append('--dispatch-urma-write')"
    host=change(host,marker,"        args+=['--num-experts','192']\n"+marker)
    marker="                        measurement=record['measurement']"
    checks="""                        assert record['num_experts']==192 and record['experts_per_rank']==6
                        assert record['model_variant']=='e192' and record['case']['num_experts']==192
                        assert record['requires_same_experts_reference'] is True
"""
    host=change(host,marker,checks+marker)
    # 参数化worker给case增加模型身份；保留模板可能存在的完整case相等校验。
    host=host.replace("record['case']==case","record['case']==dict(case,num_experts=192)")
    host=host.replace("record['case'] == case","record['case'] == dict(case,num_experts=192)")
    return add_prelaunch_diagnostics(host)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式JSON：op_mode默认no-dispatch-combine，六种非full；transport默认mte，可选urma6/urma6p2；batches默认[32]，六BS非空无重复子集；preflight_only默认false。固定E192/32p/65–68/C1/at-first/T0,T1/phase0，原生A1→TileXR B1，每case10预热30正式。两侧均MTE Dispatch；Native32真实URMA Dispatch不支持，不替代配对。失败即停，不自动重试；64p不操作。')
    args=p.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(config)<=set(('op_mode','transport','batches','preflight_only'))
    mode=config.get('op_mode','no-dispatch-combine');transport=config.get('transport','mte')
    batches=config.get('batches',[32])
    assert mode in STAGES and transport in ('mte','urma6','urma6p2')
    assert type(batches) is list and batches and len(set(batches))==len(batches)
    assert all(type(bs) is int and bs in (32,64,128,256,512,1024) for bs in batches)
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    prepared=runs/'pr3-pod2-e192-preflight-20261213/6/execution'
    proof=json.loads((prepared/'e192-preflight-proof.json').read_text(encoding='utf-8'))
    assert proof['status']=='PASS' and proof['num_experts']==192 and proof['npu_workloads_started'] is False
    assert len(proof['nodes'])==4 and all(n['cpu_layout_status']=='PASS' and n['npu_initialized'] is False and len(n['rows'])==12 for n in proof['nodes'])
    assert {n['host_extension_sha256'] for n in proof['nodes']}=={'219437f600bfbc449ceb9a522c4899dcc2aca4cc95a193ff95546bad4f11370d'}
    # 原E384请求必须已结束且cleanup确认；本任务不抢占或终止它。
    old=json.loads((runs/'pr3-pod2-resume-gmm-20261213/1/execution/stage-performance-summary.json').read_text(encoding='utf-8'))
    assert old['status']=='PASS' and old['cleanup_confirmed'] and len(old['cases'])==10
    payload=json.loads((prepared/'stage-payload-template.json').read_text(encoding='utf-8'))
    worker=(prepared/'worker_stage_e192.py').read_text(encoding='utf-8')
    assert hashlib.sha256(worker.encode()).hexdigest()==STAGE_SHA
    sdk=proof['sdk'];assert sdk['sdk_commit']=='11e3d086e1bafee2fa230ad4f28f89c706527b65'
    assert sdk['sdk_library_sha256']=='3d4de632cf389ac05bcc8824788683efcf99d54ac1a6f08b9a6b0911039701a0'
    payload['worker']=worker;payload['host']=adapt_host(payload['host'],sdk)
    controller=(prepared/'controller_e384_template.py').read_text(encoding='utf-8')
    controller=safe_bootstrap_controller(controller,len(batches)*2)
    controller=change(controller,"run_id='ep32-perf-'","run_id='ep32-e192-perf-'")
    compile(payload['host'],'e192-stage-host','exec');compile(controller,'e192-stage-controller','exec')
    plan=dict(world_size=32,num_experts=192,experts_per_rank=6,op_mode=mode,transport=transport,
        batches=batches,timers=[0,1],clock=1,align_mode='at-first',lead_us=200000,phase_trace=False,
        dispatch_urma_write=False,dispatch_algorithm='mte',worker_sha256=STAGE_SHA,candidate=CANDIDATE,
        warmups=10,iterations_per_side_per_case=30,reference_scope='FreshE192 for eachside and case; no384 reuse',
        control=dict(native='hccl',tilexr='tilexr-bootstrap'),formal_abba_completed=False)
    (output/'e192-stage-plan.json').write_text(json.dumps(plan,indent=2)+'\n',encoding='utf-8')
    if config.get('preflight_only',False):
        print(json.dumps(dict(status='PASS',purpose='E192 controller CPU adaptation only',plan=plan,npu_workloads_started=False)),flush=True)
        return
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    windows=[]
    for backend,trial in [('native','A1'),('tilexr','B1')]:
        phase=output/trial;phase.mkdir()
        status=dict(stage='PRELAUNCH_RESOURCE_CHECK',num_experts=192,backend=backend,trial=trial,npu_launch_confirmed=None)
        (output/'e192-stage-state.json').write_text(json.dumps(status)+'\n',encoding='utf-8')
        check_prelaunch_resources(payload,phase)
        requested=dict(backend=backend,transport=transport,trial=trial,mode=mode,stages=STAGES[mode],
            dispatch_urma_write=False,phase_trace=False,batches=batches,deadline_epoch=int(time.time())+2100,
            num_experts=192,model_variant='e192',purpose='32p-half-experts-priority',
            **{k:sdk[k] for k in ('sdk_commit','sdk_library_sha256','test_source_commit','host_publish_dir')})
        namespace=dict(__name__='e192_stage_window',__file__=str(phase/'script.py'),PAYLOAD=payload,REQUESTED=requested)
        exec(compile(controller,'e192-stage-controller','exec'),namespace)
        try:
            with (phase/'coordinator.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):namespace['main']()
            window=json.loads((phase/'mode-window-summary.json').read_text(encoding='utf-8'))
            assert window['status']=='PASS' and len(window['cases'])==len(batches)*2
            assert window['candidate']==CANDIDATE and window['worker_sha256']==STAGE_SHA
            nodes=json.loads((phase/'nodes.json').read_text(encoding='utf-8'))['nodes']
            assert len(nodes)==4 and all(n['status']=='PASS' and n['exit_code']==0 and n['cleanup_confirmed'] for n in nodes)
            assert all(all(v=='idle' for v in n['occupancy_after'].values()) for n in nodes)
            if windows:assert window['reference_evidence_sha256']==windows[0]['reference_evidence_sha256'],'E192 Native/TileXR reference mismatch'
            windows.append(window)
            (output/'e192-completed-windows.json').write_text(json.dumps(windows,indent=2)+'\n',encoding='utf-8')
        except BaseException:
            (output/'e192-stage-state.json').write_text(json.dumps(dict(stage='STOPPED_WITHOUT_PASS',backend=backend,trial=trial,
                active_window_exists=(phase/'active-window.json').exists(),note='保留首错和逐节点记录，不自动重试或发射依赖窗'))+'\n',encoding='utf-8')
            raise
    report=dict(status='PASS',**plan,windows=windows,paired_reference_agreement=True,cleanup_confirmed=True,
        paired_timer_cases=len(batches)*2,host_model_assertions_all_ranks=True,actual_domain_and_device_validation='PASS for thesecases only')
    (output/'e192-stage-pair-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    (output/'e192-stage-state.json').write_text(json.dumps(dict(stage='PAIR_PASS',paired_timer_cases=len(batches)*2,cleanup_confirmed=True))+'\n',encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
