"""Run one BS with one MegaMoE root, sharing it only among that BS's switch variants."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import sys
import time

from plan import DEFAULT


def retry_deadline(operation, align, callback, failed):
    for attempt, lead in enumerate([500000, 1000000, 2000000], 1):
        align.lead_us = lead
        try:
            return callback()
        except RuntimeError as error:
            match = re.fullmatch(re.escape(operation)+r': missed clock-align deadline on ranks \[([0-9]+(?:, [0-9]+)*)\]',str(error))
            if not match or any(not 0<=int(r)<64 for r in match.group(1).split(', ')) or attempt==3:
                raise
            failed(dict(operation=operation,attempt=attempt,lead_us=lead,error=str(error),discarded=True))


def worker(local_rank,cfg):
    source=Path(cfg['source']);os.chdir(source);sys.path[:0]=[str(source),str(source/'tests')]
    import torch
    import torch_npu
    import torch.distributed as dist
    import deep_gemm
    from deep_gemm.testing import bench_msprof
    from deep_gemm.testing.envs import init_dist
    from deep_gemm.mega.clock_align import ClockAlign
    from deep_gemm.mega.timer import allocate_timer, export_trace, _decode
    from test_mega_moe import MegaMoECase, sync_before_forward
    started=time.monotonic();torch.set_num_threads(1)
    rank,world,group=init_dist(local_rank,8)
    assert world==64 and rank==cfg['node']*8+local_rank
    assert (source.parent/'revision.txt').read_text().strip()==cfg['revision']
    out=Path(cfg['data'])/cfg['label'];out.mkdir(parents=True,exist_ok=True)
    path=out/f'rank{rank:04d}.json'
    bs=cfg['bs'];capacity=1024 if bs>512 else 512
    record=dict(rank=rank,revision=cfg['revision'],session=cfg['kind'],bs=bs,capacity=capacity,
                complete=False,cases=[],traces=[],timing_retries=[],stage='constructing',moe_roots=1)

    def save(stage):
        record.update(stage=stage,elapsed_seconds=time.monotonic()-started)
        temporary=path.with_suffix('.partial');temporary.write_text(json.dumps(record));temporary.replace(path)

    def set_env(env):
        for key in DEFAULT:os.environ.pop(key,None)
        os.environ.update(env)

    save('constructing');case=None
    try:
        set_env(cfg['variants'][0]['env'])
        case=MegaMoECase(group,5120,2304,384,6,capacity,num_shared_experts=1,activation_clamp=7.,with_baseline=False,routing='balanced')
        inputs={};references={};expected={}
        golden=Path('/dev/shm')/f'startup-opt-e5b6781b-20261214-1-node{rank//8}'/'golden-main'
        for seed in [0,1]:
            case.create_inputs(bs,seed_offset=seed)
            inputs[seed]=(case.x,case.topk_idx,case.topk_weights)
            references[seed]=torch.load(golden/f'bs{bs}_rank{rank:04d}_seed{seed}.pt',map_location='cpu',weights_only=True)
            counts=torch.bincount(case.topk_idx.reshape(-1)//6,minlength=64)
            counts[rank//8*8:rank//8*8+8]=0;dist.all_reduce(counts,group=group);expected[seed]=int(counts[rank].item())
        output=torch.empty((bs,5120),dtype=torch.bfloat16,device='npu')

        def bind(seed,reset=True):
            case.x,case.topk_idx,case.topk_weights=inputs[seed]
            case.buffer.x[:bs].copy_(case.x[0]);case.buffer.x_sf[:bs].copy_(case.x[1])
            case.buffer.topk_idx[:bs].copy_(case.topk_idx);case.buffer.topk_weights[:bs].copy_(case.topk_weights)
            case.y=output
            if reset:case.y.fill_(float('nan'));case.buffer._combine_urma_rows.fill_(-1)

        def verify(seed):
            actual=case.y.cpu();assert torch.isfinite(actual).all().item(),'NONFINITE_OUTPUT'
            assert torch.equal(actual.view(torch.int16),references[seed].view(torch.int16)),'REFERENCE_NOT_BITWISE_EQUAL'
            rows=case.buffer._combine_urma_rows.cpu()
            assert rows.numel()==32 and bool((rows>=0).all()) and int(rows.sum().item())==expected[seed],'URMA_ROWS_LOGICAL_CONTRACT_MISMATCH'
            return int(rows.sum().item())

        timer_groups=[v['group'] for v in cfg['variants'] if cfg.get('capture_timer1',False) and v['group'] in ['G1','G4'] and bs in [32,64]]
        timer=allocate_timer(case.buffer.buffer.device) if timer_groups else None
        save('jit_warmup');bind(0)
        deep_gemm._C.set_dry_run(True)
        try:
            if local_rank==0:
                for variant in cfg['variants']:
                    set_env(variant['env']);case.run_fused(low_latency=True)
                    if variant['group'] in timer_groups:case.run_fused(low_latency=True,timer=timer)
        finally:deep_gemm._C.set_dry_run(False)
        dist.barrier(group);torch.npu.synchronize()
        align=ClockAlign(group,500000);record['ready_seconds']=time.monotonic()-started

        def failed(event):
            record['timing_retries'].append(event);save('retry_clock_deadline')
            torch.npu.synchronize();dist.barrier(group)

        for variant in cfg['variants']:
            name,env=variant['group'],variant['env'];set_env(env)
            # Verified standalone calls follow the successful BS32 probe's synchronization.
            for repeat in range(12):
                seed=repeat%2;bind(seed);save(f'{name}/check{repeat}')
                torch.npu.synchronize();dist.barrier(group)
                case.run_fused(low_latency=True);verify(seed)
            bind(0);clocks=[];calls=0
            operation=f'{name}/bs{bs}'

            def forward():
                nonlocal calls
                calls+=1;save(f'{operation}/timing_call{calls}')
                sync_before_forward(group)
                with align.launch(operation) as (info,release):case.run_fused(low_latency=True,before_launch=release)
                info['lead_us']=align.lead_us;clocks.append(info)

            samples=out/f'{name}-bs{bs}-rank{rank:04d}.csv'
            def profile_attempt():
                nonlocal calls
                calls=0;clocks.clear();samples.unlink(missing_ok=True)
                old=os.environ.get('ASCEND_WORK_PATH')
                try:return bench_msprof(forward,kernel_names='mega_moe_impl',num_warmups=10,num_tests=30,backend='fast',barrier_comm_profiling=True,sample_csv=samples)
                finally:
                    if old is None:os.environ.pop('ASCEND_WORK_PATH',None)
                    else:os.environ['ASCEND_WORK_PATH']=old
            retry_deadline(operation,align,profile_attempt,failed)
            with samples.open(newline='') as stream:values=list(csv.DictReader(stream))
            assert [int(v['iteration']) for v in values]==list(range(1,31)) and len(clocks)==40
            durations=[float(v['duration_us']) for v in values]
            assert all(math.isfinite(v) and v>0 for v in durations)
            verify(0)
            record['pending_timing']=dict(group=name,bs=bs,samples_us=durations,clock_align_lead_us=clocks[-1]['lead_us'])
            save(f'{operation}/timing_complete')
            for repeat in range(8):
                seed=repeat%2;bind(seed);save(f'{operation}/continuous_check{repeat}')
                torch.npu.synchronize();dist.barrier(group);case.run_fused(low_latency=True);verify(seed)
            bind(0);torch.npu.synchronize();dist.barrier(group);save(f'{operation}/batch20')
            start,end=torch.npu.Event(enable_timing=True),torch.npu.Event(enable_timing=True)
            start.record()
            for _ in range(20):case.run_fused(low_latency=True)
            end.record();torch.npu.synchronize();mean=start.elapsed_time(end)*1000/20
            assert math.isfinite(mean) and mean>0;rows=verify(0)
            record['cases'].append(dict(group=name,bs=bs,capacity=capacity,env=dict(env),samples_us=durations,
                references=[info['reference_cycle'] for info in clocks[-30:]],correctness=True,bitwise_reference=True,max_diff=0,
                urma_rows=rows,expected_urma_rows=expected[0],urma_rows_correct=True,batch_mean_us=mean,batch_calls=20,
                continuous_checks=8,clock_align_lead_us=clocks[-1]['lead_us'],aligned_warmups=True))
            record.pop('pending_timing',None);save(f'{operation}/complete');dist.barrier(group)

        if timer is not None:
            from trace_summary import summarize
            for variant in cfg['variants']:
                name=variant['group']
                if name not in timer_groups:continue
                set_env(variant['env']);bind(0)
                for _ in range(10):case.run_fused(low_latency=True,timer=timer)
                torch.npu.synchronize();dist.barrier(group);save(f'{name}/bs{bs}/timer1')
                def capture():
                    with align.launch(f'{name}/bs{bs}/timer1') as (info,release):case.run_fused(low_latency=True,timer=timer,before_launch=release)
                    return info
                info=retry_deadline(f'{name}/bs{bs}/timer1',align,capture,failed);rows=verify(0)
                raw=timer.cpu().numpy();protocol,events=_decode(raw,rank)
                directory=out/f'{name}-bs{bs}-timer1';directory.mkdir(exist_ok=True)
                export_trace(raw,directory,rank=rank,clock_alignment=info)
                trace=summarize(events,info,bs,rank)
                trace.update(group=name,bs=bs,protocol=protocol,correctness=True,timer_output_bitwise_equal=True,urma_rows=rows,expected_urma_rows=expected[0])
                record['traces'].append(trace);save(f'{name}/bs{bs}/timer1_complete');del raw,events
                dist.barrier(group)
        record['complete']=True;save('COMPLETE');dist.barrier(group)
    finally:
        if case is not None:case.destroy()
        dist.destroy_process_group()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('config');cfg=json.loads(Path(parser.parse_args().config).read_text())
    import torch.multiprocessing
    torch.multiprocessing.spawn(worker,args=(cfg,),nprocs=8)


if __name__=='__main__':main()
