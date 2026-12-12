"""32p auto端口与阶段trace能力补测；先确认当前URMA主矩阵完成。"""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path

CANDIDATE='718e93f0fdfb5ff2d759bb2463849f94593a6a0a'
TEMPLATE_SHA='051fdd85ed76bead270fd9d081ccc016428448a416e23049de454e25539eff79'
WORKER_SHA='b43e456db13296bfdbf60e371d98019ffe002b31db630f4a2259a40ed5bb24a6'
DEADLINE=1797125400
PLAN=[('dispatch-combine',['dispatch','combine'],True),('no-combine',['dispatch','gmm'],True),('no-dispatch',['gmm','combine'],False)]


def adapt_controller(controller):
    old="ports='6+2' if requested['transport']=='urma6p2' else '6',"
    assert controller.count(old)==1
    return controller.replace(old,"ports=requested.get('ports','6+2' if requested['transport']=='urma6p2' else '6'),")


def adapt_host(host):
    old="assert info['port_mode']==(6 if CONFIG['ports']=='6' else 8)"
    assert host.count(old)==1
    host=host.replace(old,"assert info['port_mode']==(0 if CONFIG['ports']=='auto' and CONFIG['backend']=='native' else (6 if CONFIG['ports']=='6' else 8))")
    old="        if CONFIG.get('dispatch_urma_write'):args.append('--dispatch-urma-write')"
    assert host.count(old)==1
    host=host.replace(old,old+"\n        if CONFIG.get('phase_trace'):args.append('--dispatch-phase')")
    old="                        measurement=record['measurement']"
    assert host.count(old)==1
    checks="""                        assert CONFIG['ports']=='auto'
                        info=record['transport_info']
                        assert info['port_mode']==(0 if CONFIG['backend']=='native' else 8)
                        assert info['endpoint_widths']==[6,2]
                        if CONFIG['backend']=='tilexr':
                            assert info['requested']=='auto' and info['six_port_qps']==56 and info['two_port_qps']==8
                        if CONFIG.get('phase_trace'):
                            trace=record.get('phase_trace') or {}
                            assert record.get('dispatch_phase_requested') is True
                            assert trace.get('source')=='native_gm_timer_projection' and trace.get('op_mode')==case['mode']
                            assert trace.get('stage_exclusion')=='PASS' and trace.get('complete') is True
                            assert trace.get('dropped')==0 and trace.get('lanes')==96 and trace.get('records',0)>0
                        assert record['measurement'].get('timer')==bool(timer)
"""
    host=host.replace(old,checks+old)
    assert host.count('seconds=min(1500,')==1
    return host.replace('seconds=min(1500,','seconds=min(600,')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='显式配置JSON；默认截止09:30，固定65–68/BS32/C1/T0、T1')
    args=parser.parse_args()
    config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert config.get('deadline_epoch',DEADLINE)==DEADLINE
    output=args.args_file.resolve().parent
    runs=Path.cwd()/'runs'
    recovered=None
    if config.get('reuse_native_revalidation'):
        recovered=json.loads((runs/'pr3-pod2-auto-phase-native-revalidation-20261213/1/execution/native-revalidation-summary.json').read_text(encoding='utf-8'))
        assert recovered['status']=='PASS' and recovered['read_only'] and not recovered['npu_workloads_started']
        assert recovered['window']['worker_sha256']==WORKER_SHA and recovered['window']['candidate']==CANDIDATE
        assert recovered['window']['original_window_status']=='FAIL' and recovered['window']['validation_origin']=='saved_native_revalidation'
        assert recovered['all_ranks_validated']==32 and recovered['cleanup_confirmed']
    prior=runs/'pr3-pod2-urma-stage-matrix-20261213/1/execution/stage-matrix-summary.json'
    previous=json.loads(prior.read_text(encoding='utf-8'))
    assert previous['status']=='PASS' and previous['all_requested_pairs_completed'] and len(previous['completed_pairs'])==12
    assert all(p['status']=='PASS' and p['all_windows_cleanup_confirmed'] and p['validation_reference_agreement'] for p in previous['completed_pairs'])
    template=(runs/'pr3-pod2-dispatch-mte-pair-20261213/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(template.encode()).hexdigest()==TEMPLATE_SHA
    worker=Path(__file__).with_name('pod2_stage_capability_worker.py').read_text(encoding='utf-8')
    assert hashlib.sha256(worker.encode()).hexdigest()==WORKER_SHA
    marker="mode='dispatch';transport='mte';stages=['dispatch']"
    assert template.count(marker)==1
    prefix=template[:template.index(marker)]
    old="PAYLOAD['worker']=STAGE_WORKER"
    assert prefix.count(old)==1
    prefix=prefix.replace(old,"STAGE_WORKER=NEW_WORKER\n"+old)
    setup=dict(__name__='capability_setup',__file__=str(output/'setup.py'),NEW_WORKER=worker)
    exec(compile(prefix,'verified-stage-setup','exec'),setup)
    payload=setup['PAYLOAD'];payload['host']=adapt_host(payload['host'])
    controller=adapt_controller(setup['controller'])
    compile(payload['host'],'capability-host','exec');compile(controller,'capability-controller','exec')
    completed=[]
    for mode,stages,phase_trace in PLAN:
        windows=[]
        for backend,trial in [('native','A1'),('tilexr','B1')]:
            if recovered is not None and mode=='dispatch-combine' and backend=='native':
                windows.append(recovered['window'])
                continue
            import time
            assert time.time()<DEADLINE-240,'deadline too close; do not launch another window'
            phase=output/mode/trial;phase.mkdir(parents=True)
            status=dict(stage='running',mode=mode,backend=backend,trial=trial,ports='auto',phase_trace=phase_trace,completed_pairs=completed)
            (output/'phase-status.json').write_text(json.dumps(status)+'\n',encoding='utf-8')
            requested=dict(backend=backend,transport='urma6p2',trial=trial,mode=mode,stages=stages,dispatch_urma_write=False,
                           batches=[32],ports='auto',phase_trace=phase_trace,deadline_epoch=DEADLINE,
                           test_source_commit='5823b5e2dfb9c806d015c49d8db3f0d24242cbe1',sdk_commit='365cb557d05ffa9d94e5d04b41596d08a3df0385',purpose='32p-auto-port-and-phase-capability')
            namespace=dict(__name__='capability_window',__file__=str(phase/'script.py'),PAYLOAD=payload,REQUESTED=requested)
            exec(compile(controller,'capability-window-controller','exec'),namespace)
            with (phase/'coordinator.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):namespace['main']()
            row=json.loads((phase/'mode-window-summary.json').read_text(encoding='utf-8'))
            assert row['status']=='PASS' and len(row['cases'])==2 and row['candidate']==CANDIDATE and row['worker_sha256']==WORKER_SHA
            if windows:assert row['reference_evidence_sha256']==windows[0]['reference_evidence_sha256']
            windows.append(row)
        completed.append(dict(op_mode=mode,status='PASS',requested_ports='auto',actual_port_mode=dict(native=0,tilexr=8),endpoint_widths=[6,2],
                              phase_trace=phase_trace,phase_source='native_gm_timer_projection' if phase_trace else None,
                              bs=32,timers=[0,1],clock=1,align_mode='at-first',warmups=10,iterations_per_side=30,
                              reference_agreement=True,all_windows_cleanup_confirmed=True,worker_sha256=WORKER_SHA,
                              native_entry='existing-native-no-dispatch-api' if mode=='no-dispatch' else 'new-native-stage-crop',
                              windows=[{k:w[k] for k in ('backend','trial','control_dir','validation_origin','original_window_status') if k in w} for w in windows]))
        (output/'completed-capabilities.json').write_text(json.dumps(completed,indent=2)+'\n',encoding='utf-8')
    report=dict(status='PASS',world_size=32,candidate=CANDIDATE,worker_sha256=WORKER_SHA,capabilities=completed,
                scope='BS32/T0/T1/C1；阶段trace只覆盖dispatch-combine、no-combine；no-dispatch保留既有旧API，只补auto端口',
                dispatch_urma_write=False)
    (output/'capability-smoke-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    (output/'phase-status.json').write_text(json.dumps(report)+'\n',encoding='utf-8');print(json.dumps(report),flush=True)


if __name__=='__main__':main()
