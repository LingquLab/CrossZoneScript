"""64p恢复排队：默认六BS×T0/T1，可显式拆分BS；64卡持续空闲后启动，每窗独立验收。"""
import argparse
import ast
import contextlib
import hashlib
import json
from pathlib import Path
import re
import sys
import time

from bootstrap_ports import adapt_controller as safe_bootstrap_controller
from run_urma_stage_performance import STAGES, add_prelaunch_diagnostics
from stage64_ports import PORT_SOURCE_COMMIT, PORT_TEST_SETUP

CANDIDATE='718e93f0fdfb5ff2d759bb2463849f94593a6a0a'
WORKER_SHA='bd90ee2726ef89a03720dd96750786df8573554ef2c034ec2ac526bca3606ac4'
SOURCE_SHA='6b073942633cead9198f6f639f1e4ddce855fd1cc29449138c0262232153d17a'
BASE_SHA='62035c2f41045a00e7d3bf7b7ac16928306feb71bc475560cba41ee51ac1e847'
BATCHES=[32,64,128,256,512,1024]
STAGE_WORKER_SHA='b43e456db13296bfdbf60e371d98019ffe002b31db630f4a2259a40ed5bb24a6'


def literal_assignments(source):
    return {n.targets[0].id:ast.literal_eval(n.value) for n in ast.parse(source).body
        if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name)
        and isinstance(n.value,ast.Constant) and isinstance(n.value.value,str)}


def adapt_controller(source,case_count=12):
    changes=[('DEADLINE=1797105000','DEADLINE=QUEUE_DEADLINE'),
        ('stable=0;poll=0;deadline=time.monotonic()+120',
         "stable=0;poll=0;deadline=time.monotonic()+requested['queue_wait_seconds']"),
        ('timeout=1080)','timeout=WINDOW_SECONDS+360)')]
    for old,new in changes:
        assert source.count(old)==1,old
        source=source.replace(old,new)
    marker="        (output/'active-window.json').write_text(json.dumps(config,indent=2)+'\\n')"
    assert source.count(marker)==1
    source=source.replace(marker,marker+"\n        QUEUE_STATUS('STARTING_WINDOW',config)")
    return safe_bootstrap_controller(source,case_count)


def adapt_host(source, require_runc=False):
    old="seconds=min(900,int(CONFIG['deadline_epoch']-time.time())-60)"
    assert source.count(old)==1
    source=source.replace(old,"seconds=min(CONFIG['window_seconds'],int(CONFIG['deadline_epoch']-time.time())-60)")
    if require_runc:
        marker='execute,image=helpers.runtime()'
        assert source.count(marker)==1
        source=source.replace(marker,marker+"\nassert Path(execute[0]).name=='runc','overview runc container required'")
    return add_prelaunch_diagnostics(source)


def adapt_stage(controller,host):
    plan="plan=[dict(id='full-bs'+str(bs).zfill(4),mode='full',"
    assert controller.count(plan)==1
    controller=controller.replace(plan,"plan=[dict(id=requested['op_mode']+'-bs'+str(bs).zfill(4),mode=requested['op_mode'],")
    marker="        initialized=ssh.run(HOSTS[0],prelude+initialize,'initialize-window',timeout=30)"
    assert controller.count(marker)==1
    controller=controller.replace(marker,"        prelude+='MODE='+repr(requested['op_mode'])+'\\n'\n"+marker)
    label="run_id='ep64-perf-full-'+TRANSPORT"
    assert controller.count(label)==1
    controller=controller.replace(label,"run_id='ep64-perf-'+MODE+'-'+TRANSPORT")
    output="fingerprints[str(rank)]=row['output_sha256']"
    assert controller.count(output)==1
    controller=controller.replace(output,"fingerprints[str(rank)]=row['comparison_reference']")
    check="assert record['allocation_capacity']==1024 and record['output_sha256']"
    assert host.count(check)==1
    host=host.replace(check,"""assert record['allocation_capacity']==1024 and record['comparison_reference']['kind']
                        has_gmm='gmm' in CONFIG['stages']
                        assert (record['comparison_reference']['sha256'] is not None)==has_gmm""")
    sources="        source='/run/pr3-ep32-build/source'\n"
    assert host.count(sources)==1
    host=host.replace(sources,sources+PORT_TEST_SETUP)
    return controller,host


def read_reference(config,runs,transport,mode):
    task=config.get('reference_task')
    iteration=config.get('reference_iteration')
    if mode=='full' and transport=='mte' and task is None and iteration is None:
        path=runs/'pr3-green64-full-main-matrix-20261213/1/execution/mte/A1/full-window-summary.json'
    else:
        assert type(iteration) is int and iteration>0
        task=task or 'pr3-green64-resumed-full-20261213'
        assert re.fullmatch(r'[a-z0-9-]{1,80}',task),'invalid reference task ID'
        path=runs/task/str(iteration)/'execution/queued64-full-summary.json'
    return json.loads(path.read_text(encoding='utf-8'))


def validate_reference(reference,transport,expected_pairs,mode,worker_sha):
    assert reference['status']=='PASS' and reference['transport']==transport and reference['trial']=='A1'
    assert reference['backend']=='native' and reference['world_size']==64
    assert reference['candidate']==CANDIDATE and reference['worker_sha256']==worker_sha
    assert reference.get('op_mode','full')==mode,'reference A1 operator mode mismatch'
    assert reference['all_nodes_cleanup_confirmed']
    actual={(c['bs'],c['timer']) for c in reference['cases']}
    assert len(actual)==len(reference['cases']) and expected_pairs<=actual,'reference A1 batches mismatch'
    return actual!=expected_pairs


def subset_hash(reference,mode,expected_pairs,output):
    from direct_ssh import DirectSSH, PORTS
    from deploy_four_direct import remote_script
    from session_ssh import HELPER

    root=reference['control_dir']
    prefix='/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs/'
    prefix+=f'ep64-perf-{mode}-{reference["transport"]}-A1-'
    assert re.fullmatch(re.escape(prefix)+r'[0-9a-f]{10}',root)
    names=[f'{mode}-bs{bs:04d}-t{timer}' for bs,timer in sorted(expected_pairs)]
    remote='''import hashlib,json
from pathlib import Path
raw=(Path(ROOT)/'output-hashes.json').read_bytes()
assert len(raw)<1024*1024 and hashlib.sha256(raw).hexdigest()==EXPECTED
all_hashes=json.loads(raw)
subset={name:all_hashes[name] for name in NAMES}
assert all(set(ranks)=={str(rank) for rank in range(64)} for ranks in subset.values())
encoded=(json.dumps(subset,sort_keys=True,indent=2)+'\\n').encode()
print(json.dumps(dict(status='verified',subset_sha=hashlib.sha256(encoded).hexdigest())),flush=True)
'''
    host='7.248.102.57'
    PORTS[host]=22
    prelude=f'ROOT={root!r}\nEXPECTED={reference["output_hashes_sha256"]!r}\nNAMES={names!r}\n'
    with DirectSSH(output/'reference-logs',HELPER) as ssh:
        reply=ssh.run(host,remote_script(remote,prelude),'reference-subset',timeout=35)
    assert reply.get('status')=='verified' and re.fullmatch('[0-9a-f]{64}',reply.get('subset_sha',''))
    return reply['subset_sha']


def main(argv=None,reference_summary=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help=(
        '显式 JSON。backend 必填 native/tilexr，transport 默认 urma6，可选 mte/urma6p2。'
        'trial 默认 A1。batches 默认 [32,64,128,256,512,1024]，每 BS 固定 T0/T1/C1、MTE Dispatch、phase 关闭。'
        'op_mode 默认 full，可选六种非 full 阶段裁剪，关闭 Combine 的模式使用 mte。'
        'queue_wait_seconds 默认 14400，window_seconds 默认 1800。preflight_only 和 require_runc 默认 false。'
        'stop_at_epoch 默认 null，设置后限制新窗口启动和节点运行期限。'
        '后续窗口须引用同批次 A1，reference_task 默认历史任务，reference_iteration 默认 null。'
        'mte 未指定参考时使用已验收的历史 A1。拆分 BS 在 57 节点核查原生清单后校验所选指纹。'))
    args=parser.parse_args(argv);config=json.loads(args.args_file.read_text(encoding='utf-8'))
    backend=config['backend'];transport=config.get('transport','urma6');trial=config.get('trial','A1')
    mode=config.get('op_mode','full')
    assert backend in ('native','tilexr') and transport in ('mte','urma6','urma6p2')
    assert mode=='full' or mode in STAGES
    if mode!='full' and 'combine' not in STAGES[mode]:
        assert transport=='mte','无 Combine 阶段只安排 MTE'
    assert (backend,trial) in (('native','A1'),('tilexr','B1'),('tilexr','B2'),('native','A2'))
    batches=config.get('batches',BATCHES)
    assert type(batches) is list and batches and all(type(bs) is int and bs in BATCHES for bs in batches)
    assert len(batches)==len(set(batches)),'batches must be a nonempty unique supported subset'
    expected_pairs={(bs,t) for bs in batches for t in (0,1)};timer_cases=len(expected_pairs)
    wait=config.get('queue_wait_seconds',14400);seconds=config.get('window_seconds',1800)
    assert type(wait) is int and 120<=wait<=14400
    assert type(seconds) is int and 600<=seconds<=1800
    cutoff=config.get('stop_at_epoch')
    require_runc=config.get('require_runc',mode!='full')
    assert type(require_runc) is bool
    if mode!='full':
        assert require_runc,'64p阶段复用overview runc容器'
    started=int(time.time())
    if cutoff is not None:
        assert type(cutoff) is int and started+wait+seconds+390<cutoff,'64p窗口剩余时间不足'
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    previous=runs/'pr3-green64-full-main-matrix-20261213/3/execution/script.py'
    source=previous.read_text(encoding='utf-8');assert hashlib.sha256(source.encode()).hexdigest()==SOURCE_SHA
    saved=literal_assignments(source)
    base=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(base.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(base).body if isinstance(n,ast.Assign)
        and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    assert hashlib.sha256(payload['worker'].encode()).hexdigest()==WORKER_SHA
    validation=json.loads((runs/'pr3-green64-full-bs32-clock1-validation-20261213/2/execution/green64-bs32-validation.json').read_text(encoding='utf-8'))
    assert validation['status']=='PASS' and validation['native_tilexr_sha256_match'] and validation['candidate']==CANDIDATE
    assert len(validation['stages'])==2 and all(s['all_nodes_cleanup_confirmed'] for s in validation['stages'])
    # 原失败窗口保留；拆分批次仍执行原worker、输出及最终cleanup检查。
    payload['host']=adapt_host(saved['HOST_CODE'],require_runc);payload['resource']=saved['RESOURCE_CODE']
    controller=adapt_controller(saved['CONTROLLER'],timer_cases)
    worker_sha=WORKER_SHA
    if mode!='full':
        payload['worker']=Path(__file__).with_name('pod2_stage_capability_worker.py').read_text(encoding='utf-8')
        assert hashlib.sha256(payload['worker'].encode()).hexdigest()==STAGE_WORKER_SHA
        worker_sha=STAGE_WORKER_SHA
        controller,payload['host']=adapt_stage(controller,payload['host'])
    compile(payload['host'],'queued64-host','exec');compile(controller,'queued64-controller','exec')
    reference=None
    reference_subset=False
    if trial!='A1':
        reference=reference_summary if reference_summary is not None else read_reference(config,runs,transport,mode)
        reference_subset=validate_reference(reference,transport,expected_pairs,mode,worker_sha)
    plan=dict(backend=backend,transport=transport,trial=trial,batches=batches,timer_cases=timer_cases,
        world_size=64,hosts=['7.248.102.'+str(i) for i in range(57,65)],devices_per_host=list(range(8)),
        queue_wait_seconds=wait,window_seconds=seconds,clock=1,align_mode='at-first',lead_us=200000,
        warmups=10,iterations_per_side_per_case=30,dispatch_urma_write=False,phase_trace=False,
        candidate=CANDIDATE,worker_sha256=worker_sha,op_mode=mode,prior_failed_mte_window_preserved=True)
    if cutoff is not None:
        plan['stop_at_epoch']=cutoff
    if require_runc:
        plan['container_runtime']='runc'
    if mode!='full' and transport!='mte':
        plan['stage_tests_port_source_commit']=PORT_SOURCE_COMMIT
    (output/'queued64-plan.json').write_text(json.dumps(plan,indent=2)+'\n',encoding='utf-8')
    if config.get('preflight_only',False):
        print(json.dumps(dict(status='PASS',purpose='64p-queue-preflight',plan=plan,
            npu_workloads_started=False,host_commands_run=False,host_adaptation='PASS',controller_adaptation='PASS')),flush=True)
        return
    snapshot=runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64';sys.path.insert(0,str(snapshot))
    if reference_subset:
        reference_digest=subset_hash(reference,mode,expected_pairs,output)
    elif reference is not None:
        reference_digest=reference['output_hashes_sha256']
    requested=dict(backend=backend,transport=transport,trial=trial,batches=batches,
        queue_wait_seconds=wait,window_seconds=seconds,dispatch_urma_write=False,purpose='resumed64p-full-performance')
    if mode!='full':
        requested.update(op_mode=mode,stages=STAGES[mode],purpose='resumed64p-stage-performance')
    phase=output/'window';phase.mkdir()
    state=output/'queue-state.json'
    state.write_text(json.dumps(dict(stage='WAITING_FOR_IDLE',plan=plan,npu_workloads_started=False))+'\n',encoding='utf-8')
    def queue_status(stage,active):
        if cutoff is not None:
            assert time.time()+seconds+240<cutoff,'64p窗口准备时间不足'
        state.write_text(json.dumps(dict(stage=stage,plan=plan,control_dir=active['control'],
            note='Host仍须通过锁及空闲检查，是否已启动NPU以节点记录为准'))+'\n',encoding='utf-8')
    deadline=int(time.time())+wait+seconds+900
    if cutoff is not None:
        deadline=min(deadline,cutoff)
    namespace=dict(__name__='queued64_window',__file__=str(phase/'script.py'),PAYLOAD=payload,REQUESTED=requested,
        QUEUE_DEADLINE=deadline,WINDOW_SECONDS=seconds,QUEUE_STATUS=queue_status)
    exec(compile(controller,'queued64-controller','exec'),namespace)
    try:
        with (phase/'coordinator.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):namespace['main']()
        report=json.loads((phase/'full-window-summary.json').read_text(encoding='utf-8'))
        assert report['status']=='PASS' and report['world_size']==64 and report['all_nodes_cleanup_confirmed']
        assert len(report['cases'])==timer_cases and report['candidate']==CANDIDATE and report['worker_sha256']==worker_sha
        assert {(c['bs'],c['timer']) for c in report['cases']}==expected_pairs
        if reference is not None:
            assert report['wheel_sha256']==reference['wheel_sha256'],'same-profile Native A1 wheel mismatch'
            assert report['output_hashes_sha256']==reference_digest,'same-profile Native A1 output fingerprints mismatch'
        report.update(formal_abba_completed=False,prior_failed_mte_window_preserved=True,
            reference_a1_match=True if reference is not None else None,requested_batches=batches,timer_cases=timer_cases,op_mode=mode,
            scope=f'本次独立窗口{timer_cases}case；原失败不改写，拆窗不冒充六BS完整矩阵或ABBA，完整ABBA须独立核验四窗')
        report['configuration']=dict(hidden=5120,intermediate_hidden=2304,experts=384,topk=6,shared_experts=1,
            clamp=10,low_latency=1,routing='balanced',output='BF16',allocation_capacity=1024,
            dispatch='MTE',combine=transport,input_bytes_per_token=5280,routing_metadata_bytes_per_token=72,
            combine_bytes_per_route=10240,configured_aic=32,configured_aiv=64,actual_active_lanes='未采集',
            transfer_payload_bytes='未采集；不能用input大小代替实际传输payload',
            ccu_payload_loop_ms_bank='不适用',per_peer_bandwidth='未采集',
            topology='64rank；逻辑上限63peer/rank、2016无向对/4032方向；跨机56peer/rank、1792对/3584方向；实际激活peer/卡对、瞬时双向并发未采集',
            statistics='同轮64rank最大NPU stream event耗时的Min/P50/P95/Max，单位us；每case10预热+30正式',
            timing_boundary='full准备、JIT、clock校准及校验在event外；C1/at-first/lead200000us',
            control='Native HCCL；TileXR同域Host bootstrap，无Gloo',
            container_image='sha256:6894d9e1a4ddcaf28a062520d74e289a8d85d0aebf0f5d76ed5431418b754b2e',
            sdk_identity='沿用原64p已验收容器；本回执未重新导出SDK库哈希')
        if mode!='full':
            report['configuration'].update(dispatch='MTE' if 'dispatch' in STAGES[mode] else '-',
                combine=transport if 'combine' in STAGES[mode] else '-',
                timing_boundary='阶段准备、JIT、clock校准及校验在event外；C1/at-first/lead200000us')
            if transport!='mte':
                report['configuration']['stage_tests_port_source_commit']=PORT_SOURCE_COMMIT
        (output/'queued64-full-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        state.write_text(json.dumps(dict(stage='WINDOW_PASS',control_dir=report['control_dir'],timer_cases=timer_cases))+'\n',encoding='utf-8')
        # 完整端点及逐rank内容留在绿区；跨区仅返回每case统计和固定身份。
        exported={k:v for k,v in report.items() if k!='cases'}
        exported['cases']=[{k:c[k] for k in ('bs','timer','clock','slowest_rank_us','rank_range_us') if k in c}
            for c in report['cases']]
        print(json.dumps(exported),flush=True)
    except BaseException:
        state.write_text(json.dumps(dict(stage='STOPPED_WITHOUT_PASS',active_window_exists=(phase/'active-window.json').is_file(),
            note='保存原始异常；具体是否启动NPU及退出清理必须从节点记录核实，不自动重试'))+'\n',encoding='utf-8')
        raise


if __name__=='__main__':main()
