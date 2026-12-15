"""BS32 diagnostic: separate basic execution, aligned execution and PMU profiling."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import sys
import time

from plan import DEFAULT, REV


def worker(local_rank, cfg):
    source=Path(cfg['source']);os.chdir(source);sys.path[:0]=[str(source),str(source/'tests')]
    import torch
    import torch_npu
    import torch.distributed as dist
    import deep_gemm
    from deep_gemm.testing import bench_msprof
    from deep_gemm.testing.envs import init_dist
    from deep_gemm.mega.clock_align import ClockAlign
    from test_mega_moe import MegaMoECase, sync_before_forward
    started=time.monotonic();torch.set_num_threads(1)
    rank,world,group=init_dist(local_rank,8)
    assert world==64 and rank==cfg['node']*8+local_rank and cfg['revision']==REV
    assert (source.parent/'revision.txt').read_text().strip()==REV
    out=Path(cfg['data'])/cfg['label'];out.mkdir(parents=True,exist_ok=True)
    path=out/f'rank{rank:04d}.json'
    record=dict(rank=rank,revision=REV,session='candidate',complete=False,cases=[],diagnostics=[],stage='constructing')

    def save(stage):
        record.update(stage=stage,elapsed_seconds=time.monotonic()-started)
        temporary=path.with_suffix('.partial');temporary.write_text(json.dumps(record));temporary.replace(path)

    save('constructing');case=None
    try:
        os.environ.update(DEFAULT)
        case=MegaMoECase(group,5120,2304,384,6,512,num_shared_experts=1,activation_clamp=7.,with_baseline=False,routing='balanced')
        references={};inputs={};expected={}
        golden=Path('/dev/shm')/f'startup-opt-e5b6781b-20261214-1-node{rank//8}'/'golden-main'
        for seed in [0,1]:
            case.create_inputs(32,seed_offset=seed)
            inputs[seed]=(case.x,case.topk_idx,case.topk_weights)
            references[seed]=torch.load(golden/f'bs32_rank{rank:04d}_seed{seed}.pt',map_location='cpu',weights_only=True)
            counts=torch.bincount(case.topk_idx.reshape(-1)//6,minlength=64)
            counts[rank//8*8:rank//8*8+8]=0;dist.all_reduce(counts,group=group);expected[seed]=int(counts[rank].item())
        output=torch.empty((32,5120),dtype=torch.bfloat16,device='npu')

        def bind(seed):
            case.x,case.topk_idx,case.topk_weights=inputs[seed]
            case.buffer.x[:32].copy_(case.x[0]);case.buffer.x_sf[:32].copy_(case.x[1])
            case.buffer.topk_idx[:32].copy_(case.topk_idx);case.buffer.topk_weights[:32].copy_(case.topk_weights)
            case.y=output;case.y.fill_(float('nan'));case.buffer._combine_urma_rows.fill_(-1)

        def verify(seed):
            actual=case.y.cpu();assert torch.isfinite(actual).all().item(),'NONFINITE_OUTPUT'
            assert torch.equal(actual.view(torch.int16),references[seed].view(torch.int16)),'REFERENCE_NOT_BITWISE_EQUAL'
            rows=case.buffer._combine_urma_rows.cpu()
            assert rows.numel()==32 and bool((rows>=0).all()) and int(rows.sum().item())==expected[seed],'URMA_ROWS_LOGICAL_CONTRACT_MISMATCH'

        bind(0);save('jit_warmup');deep_gemm._C.set_dry_run(True)
        try:
            if local_rank==0:case.run_fused(low_latency=True)
        finally:deep_gemm._C.set_dry_run(False)
        dist.barrier(group);torch.npu.synchronize()
        record['ready_seconds']=time.monotonic()-started
        for mode in ['plain','aligned']:
            align=ClockAlign(group,500000) if mode=='aligned' else None
            checked=0
            for call in range(12):
                seed=call%2;bind(seed);save(f'{mode}/call{call}')
                torch.npu.synchronize();dist.barrier(group)
                if align is None:case.run_fused(low_latency=True)
                else:
                    with align.launch(f'probe/{mode}/{call}') as (_,release):case.run_fused(low_latency=True,before_launch=release)
                verify(seed);checked+=1
                record['current_checked_calls']=checked;save(f'{mode}/call{call}/complete')
            record['diagnostics'].append(dict(mode=mode,calls=checked,correctness=True,bitwise_reference=True,max_diff=0,urma_rows_correct=True,clock_align_lead_us=500000 if align else None))
            save(mode+'/complete');dist.barrier(group)
        bind(0);save('pmu_aligned/warmup_and_measurement')
        def forward():
            sync_before_forward(group)
            with align.launch('probe/pmu_aligned') as (_,release):case.run_fused(low_latency=True,before_launch=release)
        samples=out/f'probe-bs32-rank{rank:04d}.csv'
        bench_msprof(forward,kernel_names='mega_moe_impl',num_warmups=10,num_tests=30,backend='fast',barrier_comm_profiling=True,sample_csv=samples)
        verify(0)
        with samples.open(newline='') as stream:values=list(csv.DictReader(stream))
        assert [int(v['iteration']) for v in values]==list(range(1,31))
        durations=[float(v['duration_us']) for v in values]
        assert all(math.isfinite(v) and v>0 for v in durations)
        record['diagnostics'].append(dict(mode='pmu_aligned',warmups=10,samples_us=durations,correctness=True,bitwise_reference=True,max_diff=0,urma_rows_correct=True,clock_align_lead_us=500000))
        record['complete']=True;save('COMPLETE');dist.barrier(group)
    finally:
        if case is not None:case.destroy()
        dist.destroy_process_group()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('config');cfg=json.loads(Path(parser.parse_args().config).read_text())
    import torch.multiprocessing
    torch.multiprocessing.spawn(worker,args=(cfg,),nprocs=8)


if __name__=='__main__':main()
