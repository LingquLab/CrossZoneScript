import hashlib
"""32p 非full阶段配对；no-dispatch保留原生旧API，其余模式调用已有裁剪入口。"""
import argparse,json,os,sys
from pathlib import Path
from types import SimpleNamespace

def native_worker(local_rank,args,plan):
    import torch
    import torch.distributed as dist
    import deep_gemm
    from test_mega_moe import MegaMoECase
    from deep_gemm.testing.envs import init_dist
    from deep_gemm.mega.clock_align import ClockAlign
    from deep_gemm.mega.timer import allocate_timer,export_trace,collect_combine_sample
    from deep_gemm.mega.pod_union_policy import select_pod_union_flash_policy
    from megamoe_tilexr_measure import sample_launch
    rank,world,group=init_dist(local_rank,8)
    control=None;base=None;case=None;clock=None
    try:
        control=group
        capacity=max(args.allocation_capacity,max(row['tokens'] for row in plan))
        base=deep_gemm.SymmBuffer(group,384,capacity,6,5120,2304,num_shared_experts=1)
        counters=base.prepare_combine_urma([r//8 for r in range(world)],ports=getattr(args,'urma_ports','auto')) if any(row['policy']=='urma-v0' for row in plan) else None
        case=MegaMoECase(group,5120,2304,384,6,capacity,1,activation_clamp=10.,with_baseline=False,base=base)
        clock=ClockAlign(group,args.lead_us)
        transport=base.handle.combine_urma_info if counters is not None else None
        if transport is not None:
            assert transport['port_mode']==({'auto':0,'6':6,'6+2':8}[args.urma_ports])
            assert transport['endpoint_widths']==([6] if args.urma_ports=='6' else [6,2]),transport
        for item in plan:
            bs,mode,routing,policy=item['tokens'],item['mode'],item['routing'],item['policy']
            assert mode in ('full','no-dispatch')
            selected=select_pod_union_flash_policy(bs,ep=world,local_ranks=8,hidden=5120,intermediate_hidden=2304,experts=384,topk=6,shared=1,low_latency=True,force_mte=policy=='mte',force_urma_v0=policy=='urma-v0')
            assert selected.union_sync is None
            case.no_dispatch=False;case.buffer.destroy()
            case.buffer=deep_gemm.SymmBuffer(group,384,bs,6,5120,2304,num_shared_experts=1,base=base)
            case.routing=routing;case.combine_urma=selected.combine_urma
            reference=None
            for seed in (0,1,0):
                case.create_inputs(bs,seed_offset=seed)
                stats=torch.zeros(384 // world,dtype=torch.int32,device='npu')
                with clock.launch('correctness') as (_,before):
                    case.run_fused(stats,low_latency=True,before_launch=before,no_dispatch=False)
                    torch.npu.synchronize()
                actual=case.y.cpu();assert torch.isfinite(actual.float()).all()
                if seed==0 and reference is not None:torch.testing.assert_close(actual,reference,rtol=0,atol=0)
                if seed==0:reference=actual.clone()
                expected=torch.bincount(case.topk_idx.flatten(),minlength=384).to(torch.int32)
                dist.all_reduce(expected,group=control)
                torch.testing.assert_close(stats.cpu(),expected.cpu()[rank*(384 // world):(rank+1)*(384 // world)],rtol=0,atol=0)
                if case.combine_urma:
                    local_counts=torch.bincount(case.topk_idx.flatten(),minlength=384).to(torch.int32)
                    peers=[torch.empty_like(local_counts) for _ in range(world)]
                    dist.all_gather(peers,local_counts,group=control)
                    expected_rows=sum(int(row[rank*(384//world):(rank+1)*(384//world)].sum()) for source_rank,row in enumerate(peers) if source_rank//8!=rank//8)
                    assert sum(counters.cpu().tolist())==expected_rows
                    saved=actual.clone();case.run_fused(low_latency=True,combine_urma=False,no_dispatch=False)
                    torch.npu.synchronize();torch.testing.assert_close(case.y.cpu(),saved,rtol=0,atol=0)
            if mode=='no-dispatch':
                case.run_fused(low_latency=True,no_dispatch=False)
                torch.npu.synchronize();case.buffer.prepare_no_dispatch()
            for timer_on in args.timer_order:
                root=args.output/(item['id']+'-t'+str(timer_on));root.mkdir(parents=True,exist_ok=True)
                timer=allocate_timer('npu') if timer_on else None
                alignments=[];combine=[]
                def prepare():
                    expected=reference
                    stats=None
                    torch.npu.synchronize();dist.barrier(control)
                    cm=clock.launch(mode);info,before=cm.__enter__()
                    return stats,expected,cm,info,before
                def launch(context,ready):
                    return case.run_fused(context[0],low_latency=True,timer=timer,before_launch=ready,no_dispatch=mode=='no-dispatch')
                def after(context,result):
                    context[2].__exit__(None,None,None);alignments.append(context[3])
                    torch.testing.assert_close(result.cpu(),context[1],rtol=0,atol=0)
                    if timer is not None:combine.append(collect_combine_sample(timer,rank))
                if timer is not None:
                    for _ in range(11):
                        context=prepare()
                        try:
                            launch(context,context[4]);torch.npu.synchronize()
                        except BaseException:
                            context[2].__exit__(*sys.exc_info());raise
                        after(context,case.y)
                    export_trace(timer.cpu().numpy(),root,rank=rank,clock_alignment=alignments[-1])
                combine.clear()
                measurement=sample_launch(launch,prepare=prepare,before_launch=lambda context:context[4](),after_launch=after,defer_ready=True,warmups=args.warmups,iterations=args.iterations)
                measurement.update(timer=bool(timer_on),clock_align=True)
                record=dict(backend='native-current-existing-full-api',rank=rank,world_size=world,case=item,timer=timer_on,clock_align=True,lead_us=args.lead_us,correctness='PASS',measurement=measurement,clock_alignment=alignments,combine_backend=selected.backend,entry='current fixed candidate MegaMoECase.run_fused with common stream-event sampler', dispatch='native-mte', combine='native-urma-v0' if selected.combine_urma else 'mte', align_mode='at-first')
                record['output_sha256']=hashlib.sha256(reference.view(torch.int16).numpy().tobytes()).hexdigest()
                record.update(allocation_capacity=capacity,candidate=args.candidate,validation_control='hccl',torch_process_group_initialized=True,transport_info=transport)
                record['workspace_progress_blocks']=deep_gemm._C._mega_moe_no_dispatch_views(case.buffer.handle,384,bs,6,5120,2304,1)[2].shape[0]
                if timer_on:record['combine_measurement']=dict(timing='native_gm_timer_combine_envelope',warmups=args.warmups,measured=args.iterations,samples=[dict(iteration=i+1,duration_us=row['combine_envelope_us']) for i,row in enumerate(combine[args.warmups:])])
                if counters is not None and case.combine_urma:record['urma_rows']=counters.cpu().tolist();record['urma_info']=case.buffer.handle.combine_urma_info
                (root/('rank'+str(rank).zfill(4)+'_benchmark.json')).write_text(json.dumps(record,indent=2))
                if rank==0:print(json.dumps(dict(event='case_passed',backend='native-current-existing-full-api',case=item['id'],timer=timer_on,ranks=world,iterations=args.iterations)),flush=True)
                dist.barrier(control)
    finally:
        clock=None
        if case is not None:case.destroy()
        if base is not None:base.destroy()
        dist.destroy_process_group()

def stage_comparison_reference(item,record):
    if item['mode']=='full':
        assert record['rounds']==3 and record['finite_output']=='PASS' and record['repeated_output']=='PASS'
        assert record['expert_counts']=='PASS' and record['mte_combine_reference']=='PASS' and record['output_sha256']
        return dict(kind='full-mte-combine-reference',sha256=record['output_sha256'])
    samples=record['samples'];assert len(samples)==3 and all(s['correctness']=='PASS' for s in samples)
    reference=samples[-1]
    if 'gmm' in reference['executed_stages']:
        assert samples[0]['reference_output_sha256']==reference['reference_output_sha256']
        digest=reference['reference_output_sha256']
    else:
        assert all(s['no_gmm_progress_checks']>0 for s in samples)
        digest=None
    return dict(kind=reference['output_reference'],sha256=digest)


def tilexr_worker(local_rank,args,plan):
    import torch
    import torch.distributed as dist
    from megamoe_tilexr_dispatch import test
    from megamoe_tilexr_control import RankInfo
    native=args.backend=='native'
    rank=int(os.environ['RANK'])*8+local_rank
    world=int(os.environ['WORLD_SIZE'])*8
    group=RankInfo(rank,world);native_group=None
    if native:
        from datetime import timedelta
        # 阶段入口的逻辑索引与校验 tensor 默认在 CPU；不使用会改变默认 device 的 full helper。
        torch.npu.set_device(local_rank)
        dist.init_process_group('hccl',init_method=f'tcp://{os.environ["MASTER_ADDR"]}:{os.environ["MASTER_PORT"]}',
            rank=rank,world_size=world,timeout=timedelta(seconds=300))
        group=native_group=dist.group.WORLD
    sequence=0;port=int(os.environ['MASTER_PORT'])
    try:
        for item in plan:
            for timer_on in args.timer_order:
                os.environ['MASTER_PORT']=str(port+sequence*2)
                root=args.output/(item['id']+'-t'+str(timer_on));root.mkdir(parents=True,exist_ok=True)
                options=SimpleNamespace(comm_backend='hccl' if native else 'tilexr',
                    dispatch_urma_write=args.dispatch_urma_write,urma_ports=args.urma_ports,allocation_capacity=args.allocation_capacity,
                    align_mode='at-first',num_processes=8,configs=[((5120,2304),384,6,item['tokens'],1,None,10.)],
                    op_mode=item['mode'],routing=item['routing'],combine_policy=item['policy'],low_latency=True,
                    tilexr_install=args.tilexr_install,tilexr_source=args.tilexr_source,tilexr_domain=123,
                    tilexr_rounds=3,clock_align=1,clock_align_lead_us=args.lead_us,
                    samples_dir=root,timer_dir=root if timer_on else None,timer_warmups=10,
                    dispatch_phase_dir=(root/'phase-trace') if args.dispatch_phase else None,measure_timer=True,
                    measure_combine=bool(timer_on and item['mode'] in ('no-dispatch','combine','dispatch-combine')))
                test(local_rank,options,control_group=group,native_group=native_group)
                raw=root/f'rank{rank:04d}_tilexr_dispatch.json';[record]=json.loads(raw.read_text())
                record.update(backend='native-stage-crop' if native else 'tilexr-stage',case=item,
                    timer=timer_on,candidate=args.candidate,lead_us=args.lead_us,correctness='PASS',
                    entry_kind='new-native-stage-crop' if native else 'tilexr-stage')
                record.update(urma_ports_requested=args.urma_ports,dispatch_urma_write_requested=args.dispatch_urma_write,dispatch_phase_requested=args.dispatch_phase)
                if args.dispatch_phase:
                    trace=record.get('phase_trace') or {}
                    assert trace.get('source')==('urma_device_phase' if args.dispatch_urma_write else 'native_gm_timer_projection')
                    assert trace.get('op_mode')==item['mode'] and trace.get('stage_exclusion')=='PASS'
                    assert trace.get('complete') is True and trace.get('dropped')==0 and trace.get('lanes')==96 and trace.get('records',0)>0
                    assert trace.get('aligned_clock_coordinates')=='rank0'
                    trace_path=root/'phase-trace'/('case000_bs'+str(item['tokens']))/f'rank{rank:04d}_dispatch_phase.npy'
                    assert trace_path.is_file() and trace.get('file')==trace_path.name
                    assert json.loads(trace_path.with_suffix('.json').read_text())==trace
                assert record['clock_align'] and record['validation_control']==('hccl' if native else 'tilexr-bootstrap')
                assert record['torch_process_group_initialized']==native
                record['comparison_reference']=stage_comparison_reference(item,record)
                if item['policy']=='urma-v0':
                    info=record['transport_info']
                    expected_port_mode=0 if native and args.urma_ports=='auto' else (6 if args.urma_ports=='6' else 8)
                    assert info['port_mode']==expected_port_mode
                    assert info['endpoint_widths']==([6] if args.urma_ports=='6' else [6,2])
                (root/f'rank{rank:04d}_benchmark.json').write_text(json.dumps(record,indent=2)+'\n')
                if rank==0:print(json.dumps(dict(event='case_passed',backend=args.backend,mode=item['mode'],case=item['id'],timer=timer_on,ranks=world)),flush=True)
                sequence+=1
    finally:
        error=sys.exception()
        if native and dist.is_initialized():
            try:dist.destroy_process_group(native_group)
            except BaseException as cleanup:
                if error is None:raise
                error.add_note('HCCL group cleanup failed: '+str(cleanup))

def worker(local_rank,args):
    sys.path.insert(0,str(args.common_tests));sys.path.insert(0,str(args.source/'tests'))
    import torch,torch_npu,deep_gemm
    assert Path(deep_gemm._C.__file__).resolve().is_relative_to(args.expected_extension_root.resolve())
    assert deep_gemm._C._tilexr_combine_protocol_version==2
    plan=json.loads(args.plan.read_text())
    if args.backend=='native' and all(item['mode']=='no-dispatch' for item in plan):
        native_worker(local_rank,args,plan)
        for item in plan:
            for timer in args.timer_order:
                path=args.output/(item['id']+'-t'+str(timer))/f'rank{int(os.environ["RANK"])*8+local_rank:04d}_benchmark.json'
                record=json.loads(path.read_text())
                record.update(entry_kind='existing-native-no-dispatch-api',comparison_reference=dict(kind='full',sha256=record['output_sha256']))
                path.write_text(json.dumps(record,indent=2)+'\n')
    else:tilexr_worker(local_rank,args,plan)
    assert not torch.distributed.is_initialized()
    rank=int(os.environ['RANK'])*8+local_rank
    (args.output/f'rank{rank:04d}_cleanup.json').write_text(json.dumps(dict(rank=rank,cleanup_completed=True,torch_process_group_initialized=False))+'\n')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend',choices=['native','tilexr'],required=True)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--expected-extension-root',type=Path,required=True,help='已验证扩展目录，不允许加载其他Host扩展')
    parser.add_argument('--candidate',required=True,help='固定候选提交')
    parser.add_argument('--allocation-capacity',type=int,default=1024,help='最大分配容量，默认1024')
    parser.add_argument('--urma-ports',choices=['auto','6','6+2'],default='6',help='显式URMA端口；默认6，仅URMA用例生效')
    parser.add_argument('--dispatch-phase',action='store_true',help='独立捕获阶段trace，默认关闭；正式timer仍由timer-order决定')
    parser.add_argument('--dispatch-urma-write',action='store_true',help='TileXR启用URMA Dispatch，默认关闭')
    parser.add_argument('--common-tests',type=Path,required=True)
    parser.add_argument('--plan',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--timer-order',type=lambda s:[int(x) for x in s.split(',')],default=[0,1])
    parser.add_argument('--lead-us',type=int,default=200000)
    parser.add_argument('--warmups',type=int,default=10)
    parser.add_argument('--iterations',type=int,default=30)
    parser.add_argument('--tilexr-source',type=Path)
    parser.add_argument('--tilexr-install',type=Path)
    args=parser.parse_args()
    if args.warmups!=10 or args.iterations!=30:parser.error('正式配对固定10预热、30正式')
    if args.backend=='native' and args.dispatch_urma_write:parser.error('本原生full包装不提供URMA Dispatch')
    if args.allocation_capacity!=1024:parser.error('本轮固定最大分配容量1024')
    if any(x not in (0,1) for x in args.timer_order):parser.error('timer order must contain only 0/1')
    import torch.multiprocessing
    torch.multiprocessing.spawn(worker,args=(args,),nprocs=8)
