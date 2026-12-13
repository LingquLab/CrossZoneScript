"""原生64p真实URMA Dispatch＋MTE Combine，BS32/T0/C1独立小窗；不替代双URMA6配对。"""
import argparse
import ast
import contextlib
import hashlib
import json
from pathlib import Path
import sys
import time

from run_queued64_full import CANDIDATE, SOURCE_SHA, BASE_SHA, WORKER_SHA, literal_assignments, adapt_controller, adapt_host


def change(source,before,after):
    assert source.count(before)==1,before
    return source.replace(before,after)


def adapt_worker(worker):
    assert hashlib.sha256(worker.encode()).hexdigest()==WORKER_SHA
    worker=change(worker,
        'base=deep_gemm.SymmBuffer(group,384,capacity,6,5120,2304,num_shared_experts=1)',
        'base=deep_gemm.SymmBuffer(group,384,capacity,6,5120,2304,num_shared_experts=1,dispatch_urma_write=True)\n        assert world==64 and base.handle.dispatch_urma_write and args.timer_order==[0]')
    worker=change(worker,"dispatch='native-mte'","dispatch='native-hcomm-urma-write'")
    worker=change(worker,
        "record['workspace_progress_blocks']=deep_gemm._C._mega_moe_no_dispatch_views(case.buffer.handle,384,bs,6,5120,2304,1)[2].shape[0]",
        "assert case.buffer.handle.dispatch_urma_write\n                record['dispatch_urma_write_actual']=True\n                record['paired_comparison_eligible']=False\n                record['dispatch_port_policy']='native-auto; actual endpoint widths not exported by this fixed Host; do not infer six-port or publish paired percentage'\n                record['workspace_progress_blocks']=deep_gemm._C._tilexr_stage_views(case.buffer.handle,384,bs,6,5120,2304,1)['progress'].shape[1]")
    worker=change(worker,
        "if args.backend=='native' and args.dispatch_urma_write:parser.error('本原生full包装不提供URMA Dispatch')",
        "if not (args.backend=='native' and args.dispatch_urma_write and args.timer_order==[0]):parser.error('本窗口仅原生URMA Dispatch/64p/T0')")
    # 独立小窗禁止扩为其他BS或URMA Combine，使用现有原生64p支持范围。
    worker=change(worker,"plan=json.loads(args.plan.read_text())",
        "plan=json.loads(args.plan.read_text())\n    assert len(plan)==1 and plan[0]['tokens']==32 and plan[0]['mode']=='full' and plan[0]['policy']=='mte'")
    compile(worker,'native64-urma-worker','exec')
    return worker


def adapt_templates(host,controller):
    host=adapt_host(host)
    host=change(host,"cases_verified=len(CONFIG['plan'])*2","cases_verified=len(CONFIG['plan'])*len(CONFIG['timer_order'])")
    marker="                        assert record['allocation_capacity']==1024 and record['output_sha256']"
    host=change(host,marker,marker+"\n                        assert record['dispatch']=='native-hcomm-urma-write' and record['dispatch_urma_write_actual'] is True\n                        assert record['combine']=='mte' and record['paired_comparison_eligible'] is False")
    controller=adapt_controller(controller,1)
    controller=change(controller,"timer_order=[1,0] if reverse else [0,1]","timer_order=[0]")
    controller=change(controller,"expected=len(config['plan'])*2","expected=len(config['plan'])*len(config['timer_order'])")
    controller=change(controller,"run_id='ep64-perf-full-'","run_id='ep64-native-urma-dispatch-full-'")
    compile(host,'native64-urma-host','exec');compile(controller,'native64-urma-controller','exec')
    return host,controller


def verify_idle_rejection(previous):
    state=json.loads((previous/'native64-urma-state.json').read_text(encoding='utf-8'))
    phase=previous/'native-A1'
    assert state['stage']=='STOPPED_WITHOUT_PASS' and state['active_window_exists'] is False
    assert not (phase/'active-window.json').exists(), 'previous window identity exists; inspect effects instead of relaunch'
    assert not (phase/'full-window-summary.json').exists()
    assert not (previous/'native64-urma-summary.json').exists()
    wait=json.loads((phase/'resource-wait.json').read_text(encoding='utf-8'))
    assert type(wait['stable']) is int and wait['stable']<6
    return dict(previous_stage=state['stage'],stable=wait['stable'],
        no_active_window_verified=True,npu_workloads_started=False,
        reason='previous attempt ended at idle gate before window initialization')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='显式JSON；preflight_only默认false；queue_wait_seconds默认120，上限3600；window_seconds默认600，上限900；resume_after_idle_iteration默认null，显式正整数时必须先核对前轮在idle gate结束且没有active-window，再继续等待。固定57–64各0–7、原生URMA Dispatch/MTE Combine/BS32/T0/C1/phase0，10预热30正式；不启动TileXR、不计算后端百分比。')
    args=parser.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(config)<=set(('preflight_only','queue_wait_seconds','window_seconds','resume_after_idle_iteration'))
    wait=config.get('queue_wait_seconds',120);seconds=config.get('window_seconds',600)
    assert type(wait) is int and 120<=wait<=3600 and type(seconds) is int and 600<=seconds<=900
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    previous_iteration=config.get('resume_after_idle_iteration')
    if previous_iteration is not None:
        assert type(previous_iteration) is int and previous_iteration>0
        previous=runs/'pr3-green64-native-urma-dispatch-small-20261213'/str(previous_iteration)/'execution'
        assert previous.resolve()!=output.resolve()
        proof=verify_idle_rejection(previous)
        (output/'previous-idle-rejection-proof.json').write_text(json.dumps(proof,indent=2)+'\n',encoding='utf-8')
    original=(runs/'pr3-green64-full-main-matrix-20261213/3/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(original.encode()).hexdigest()==SOURCE_SHA
    saved=literal_assignments(original)
    base=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(base.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(base).body if isinstance(n,ast.Assign)
        and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    worker=adapt_worker(payload['worker']);host,controller=adapt_templates(saved['HOST_CODE'],saved['CONTROLLER'])
    payload.update(worker=worker,host=host,resource=saved['RESOURCE_CODE'])
    worker_sha=hashlib.sha256(worker.encode()).hexdigest()
    plan=dict(world_size=64,backend='native',dispatch='native-hcomm-urma-write',combine='mte',bs=32,timer=0,
        clock=1,align_mode='at-first',lead_us=200000,warmups=10,iterations=30,phase_trace=False,
        candidate=CANDIDATE,worker_sha256=worker_sha,queue_wait_seconds=wait,window_seconds=seconds,
        paired_comparison_eligible=False,port_policy='native-auto; actual widths uncollected, no paired percentage',
        native64_urma6_combine_supported=False,scope='本候选原生64p URMA Dispatch仅支持MTE Combine/T0；不冒充URMA/URMA6或纯Dispatch')
    (output/'native64-urma-plan.json').write_text(json.dumps(plan,indent=2)+'\n',encoding='utf-8')
    if config.get('preflight_only',False):
        print(json.dumps(dict(status='PASS',purpose='CPU runner adaptation only',plan=plan,npu_workloads_started=False,host_commands_run=False)),flush=True)
        return
    snapshot=runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'
    sys.path.insert(0,str(snapshot))
    phase=output/'native-A1';phase.mkdir()
    status=output/'native64-urma-state.json'
    status.write_text(json.dumps(dict(stage='WAITING_FOR_IDLE',plan=plan,npu_workloads_started=False))+'\n',encoding='utf-8')
    def queue_status(stage,active):
        status.write_text(json.dumps(dict(stage=stage,plan=plan,control_dir=active['control'],
            note='是否启动NPU与cleanup以节点最终记录为准'))+'\n',encoding='utf-8')
    namespace=dict(__name__='native64_urma_window',__file__=str(phase/'script.py'),PAYLOAD=payload,
        REQUESTED=dict(backend='native',transport='mte',trial='A1',batches=[32],dispatch_urma_write=True,
            queue_wait_seconds=wait,window_seconds=seconds,purpose='actual-native64-urma-dispatch-supported-small-window'),
        QUEUE_DEADLINE=int(time.time())+wait+seconds+900,WINDOW_SECONDS=seconds,QUEUE_STATUS=queue_status)
    exec(compile(controller,'native64-urma-controller','exec'),namespace)
    try:
        with (phase/'coordinator.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):namespace['main']()
        report=json.loads((phase/'full-window-summary.json').read_text(encoding='utf-8'))
        assert report['status']=='PASS' and report['world_size']==64 and len(report['cases'])==1
        assert report['worker_sha256']==worker_sha and report['all_nodes_cleanup_confirmed']
        case,=report['cases'];assert case['bs']==32 and case['timer']==0
        from direct_ssh import DirectSSH
        from session_ssh import HELPER
        from deploy_four_direct import remote_script
        verify="""import json
from pathlib import Path
actual=Path(CONTROL)
reference=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs/ep64-perf-full-urma6-A1-ae608f7b18')
summary=json.loads((reference/'summary.json').read_text())
assert summary['status']=='PASS' and summary['backend']=='native' and summary['candidate']==CANDIDATE and summary['all_nodes_cleanup_confirmed']
a=json.loads((actual/'output-hashes.json').read_text());b=json.loads((reference/'output-hashes.json').read_text())
key='full-bs0032-t0'
assert set(a)=={key} and set(a[key])=={str(i) for i in range(64)}
assert a[key]==b[key],'actual URMA Dispatch output differs from preserved Native MTE output reference'
print(json.dumps(dict(output_reference_match=True,reference_scope='correctness hashes only; never reuse MTE performance as URMA baseline')))
"""
        with DirectSSH(output/'output-reference-logs',HELPER) as ssh:
            reference=ssh.run('7.248.102.57',remote_script(verify,'CONTROL='+repr(report['control_dir'])+'\nCANDIDATE='+repr(CANDIDATE)+'\n'),'native64-urma-output-check',timeout=45)
        assert reference.get('output_reference_match') is True,reference
        report.update(plan,all_nodes_cleanup_confirmed=True,npu_workloads_started=True,formal_abba_completed=False)
        report.update(output_reference_match=True,reference_scope='historical MTE hashes only, not performance comparison')
        (output/'native64-urma-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        status.write_text(json.dumps(dict(stage='WINDOW_PASS',control_dir=report['control_dir']))+'\n',encoding='utf-8')
        # 当前只通报验证状态；实际端点未采集前不输出误导性的后端配对性能。
        print(json.dumps({k:report[k] for k in ('status','world_size','backend','dispatch','combine','bs','timer','clock',
            'candidate','worker_sha256','control_dir','all_nodes_cleanup_confirmed','npu_workloads_started',
            'paired_comparison_eligible','port_policy','native64_urma6_combine_supported','scope','output_reference_match','reference_scope')}),flush=True)
    except BaseException:
        status.write_text(json.dumps(dict(stage='STOPPED_WITHOUT_PASS',active_window_exists=(phase/'active-window.json').is_file(),
            note='不自动重试；保留异常与逐节点启动/退出/cleanup证据'))+'\n',encoding='utf-8')
        raise


if __name__=='__main__':main()
