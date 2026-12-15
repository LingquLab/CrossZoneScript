"""Pod2 纯 URMA Combine 的原生与 TileXR 复测，沿用原 32p 阶段入口。"""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import time

from bootstrap_ports import adapt_controller as safe_bootstrap_controller
from run_urma_stage_performance import add_prelaunch_diagnostics
from run_stage_capability_smokes import TEMPLATE_SHA, WORKER_SHA


def replace_once(text, old, new):
    assert text.count(old)==1, old
    return text.replace(old,new)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help=(
        '显式 JSON。transport 必填 urma6/urma6p2，preflight_only 默认 false，'
        'window_seconds 默认 900（600～1800）。六 BS、T0/T1/C1、10 预热和 30 正式轮，'
        '原生 A1→TileXR B1→B2→原生 A2。单窗失败即退出并保存证据。'))
    args=parser.parse_args()
    config=json.loads(args.args_file.read_text(encoding='utf-8'))
    transport=config['transport']
    seconds=config.get('window_seconds',900)
    assert transport in ('urma6','urma6p2') and type(seconds) is int and 600<=seconds<=1800
    output=args.args_file.resolve().parent
    runs=Path.cwd()/'runs'
    template=(runs/'pr3-pod2-dispatch-mte-pair-20261213/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(template.encode()).hexdigest()==TEMPLATE_SHA
    marker="mode='dispatch';transport='mte';stages=['dispatch']"
    assert template.count(marker)==1
    prefix=template[:template.index(marker)]
    # 所有历史依赖均已结束，避免本次只读准备等待历史任务。
    prefix=replace_once(prefix,'wait_deadline=time.monotonic()+600','wait_deadline=time.monotonic()')
    worker=Path(__file__).with_name('pod2_stage_capability_worker.py').read_text(encoding='utf-8')
    assert hashlib.sha256(worker.encode()).hexdigest()==WORKER_SHA
    prefix=replace_once(prefix,"PAYLOAD['worker']=STAGE_WORKER",
        "STAGE_WORKER=RETEST_WORKER\nPAYLOAD['worker']=STAGE_WORKER")
    setup=dict(__name__='combine32_retest_setup',__file__=str(output/'setup.py'),RETEST_WORKER=worker)
    exec(compile(prefix,'verified32-stage-setup','exec'),setup)
    payload=setup['PAYLOAD']
    assert hashlib.sha256(payload['worker'].encode()).hexdigest()==WORKER_SHA
    controller=safe_bootstrap_controller(setup['controller'],12)
    controller=replace_once(controller,"run_id='ep32-perf-'","run_id='ep32-combine-retest-'")
    controller=replace_once(controller,'timeout=2080)','timeout=WINDOW_SECONDS+360)')
    host=add_prelaunch_diagnostics(payload['host'])
    host=replace_once(host,'seconds=min(1500,','seconds=min(CONFIG[\'window_seconds\'],')
    host=replace_once(host,'execute,image=helpers.runtime()',
        "execute,image=helpers.runtime()\nassert Path(execute[0]).name=='runc','overview runc container required'")
    provenance="""    provenance={}
    runtime_state=json.loads(subprocess.check_output(execute[:-2]+['state','deepep-tilexr-pr3'],timeout=15))
    tests_root=Path('/proc')/str(runtime_state['pid'])/'root'/CONFIG['test_source'].lstrip('/')/'tests'
    for name in ('megamoe_tilexr_dispatch.py','megamoe_domains.py','megamoe_tilexr_modes.py','megamoe_tilexr_timing.py','megamoe_tilexr_measure.py'):
        path=tests_root/name
        provenance[name]=hashlib.sha256(path.read_bytes()).hexdigest()
    write(local/'retest-provenance.json',dict(image=image,source_sha256=provenance))
"""
    host=replace_once(host,"    (local/'worker.py').write_text(WORKER_CODE)",
        provenance+"    (local/'worker.py').write_text(WORKER_CODE)")
    payload['host']=host
    compile(host,'combine32-retest-host','exec')
    compile(controller,'combine32-retest-controller','exec')
    sdk=setup['sdk']
    plan=dict(world_size=32,hosts=['7.248.102.'+str(i) for i in range(65,69)],devices_per_host=list(range(8)),
        mode='combine',transport=transport,dispatch_urma_write=False,phase_trace=False,
        candidate=setup['build']['candidate'],wheel_sha256=setup['build']['wheel_sha256'],
        worker_sha256=WORKER_SHA,test_source_commit=sdk['test_source_commit'],sdk_commit='365cb557d05ffa9d94e5d04b41596d08a3df0385',
        clock=1,align_mode='at-first',lead_us=200000,warmups=10,iterations_per_window=30,
        window_seconds=seconds,order=['A1','B1','B2','A2'],preflight_only=config.get('preflight_only',False))
    (output/'retest-plan.json').write_text(json.dumps(plan,indent=2)+'\n',encoding='utf-8')
    if config.get('preflight_only',False):
        print(json.dumps(dict(status='PASS',plan=plan,npu_workloads_started=False)),flush=True)
        return
    windows=[]
    for backend,trial in [('native','A1'),('tilexr','B1'),('tilexr','B2'),('native','A2')]:
        phase=output/trial
        phase.mkdir()
        state=output/'retest-state.json'
        state.write_text(json.dumps(dict(stage='RUNNING',backend=backend,trial=trial,
            completed=[r['trial'] for r in windows]))+'\n',encoding='utf-8')
        requested=dict(backend=backend,transport=transport,trial=trial,mode='combine',stages=['combine'],
            dispatch_urma_write=False,phase_trace=False,window_seconds=seconds,
            deadline_epoch=int(time.time())+seconds+500,test_source_commit=sdk['test_source_commit'],
            test_source=sdk['test_source'],sdk_commit=plan['sdk_commit'])
        namespace=dict(__name__='combine32_retest_window',__file__=str(phase/'script.py'),
            PAYLOAD=payload,REQUESTED=requested,WINDOW_SECONDS=seconds)
        exec(compile(controller,'combine32-retest-controller','exec'),namespace)
        try:
            with (phase/'coordinator.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):
                namespace['main']()
            report=json.loads((phase/'mode-window-summary.json').read_text(encoding='utf-8'))
            assert report['status']=='PASS' and report['world_size']==32 and len(report['cases'])==12
            assert report['worker_sha256']==WORKER_SHA and report['wheel_sha256']==plan['wheel_sha256']
            assert {(r['bs'],r['timer']) for r in report['cases']}=={(bs,t) for bs in (32,64,128,256,512,1024) for t in (0,1)}
            nodes=json.loads((phase/'nodes.json').read_text(encoding='utf-8'))['nodes']
            assert len(nodes)==4 and all(r['status']=='PASS' and r['cleanup_confirmed'] and r['exit_code']==0 for r in nodes)
            assert all(all(v=='idle' for v in r['occupancy_after'].values()) for r in nodes)
            if windows:
                assert report['reference_evidence_sha256']==windows[0]['reference_evidence_sha256']
            windows.append(report)
            (output/'completed-windows.json').write_text(json.dumps(windows,indent=2)+'\n',encoding='utf-8')
        except BaseException:
            state.write_text(json.dumps(dict(stage='FAILED',backend=backend,trial=trial,
                completed=[r['trial'] for r in windows],active_window_exists=(phase/'active-window.json').is_file()))+'\n',encoding='utf-8')
            raise
    result=dict(status='PASS',plan=plan,all_windows_cleanup_confirmed=True,reference_agreement=True,windows=windows)
    (output/'combine-retest-summary.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    state.write_text(json.dumps(dict(stage='PASS',completed=plan['order']))+'\n',encoding='utf-8')
    print(json.dumps(result),flush=True)


if __name__=='__main__':
    main()
