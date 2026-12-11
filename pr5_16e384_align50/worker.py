"""PR5 TileXR full path, borrowed-mailbox clock alignment, and matching 50/50 Events."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sys

import torch
import torch_npu
import deep_gemm

TASK=Path(__file__).parent
sys.path.insert(0,str(TASK/'snapshot/tests'))
from test_mega_moe import make_npu_fp4,make_npu_fp8,make_topk
from megamoe_tilexr_control import RankInfo
from megamoe_tilexr_dispatch import DispatchDomain
from megamoe_tilexr_timing import TileXRTiming
from deep_gemm.mega.timer import CYCLES_PER_US

ROOT=Path('/tmp/codex-pr5-ep32-948612e9')


def main():
    rank,local=int(os.environ['RANK']),int(os.environ['LOCAL_RANK'])
    assert int(os.environ['WORLD_SIZE'])==16
    result_path=TASK/'results'/os.environ['PR5_RUN_ID']/f'rank{rank:04d}.json';result_path.parent.mkdir(parents=True,exist_ok=True)
    row=dict(rank=rank,local_rank=local,pass_=False,stage='init_tilexr',commit='70e99214f72437e14fc102f1192d008d077e29ee',
             pr_source_modified=False,dispatch='tilexr-udma-write',combine='tilexr-urma-v0',timer=False,
             clock_alignment=True,clock_align_lead_us=200000,warmups=50,iterations=50)
    def save():result_path.write_text(json.dumps(row,indent=2))
    save()
    try:
        torch.npu.set_device(local);torch.set_default_dtype(torch.bfloat16);torch.set_default_device('npu')
        os.environ['TILEXR_COMM_ID']=os.environ['MASTER_ADDR']+':32648'
        group=RankInfo(rank,16)
        weights=deep_gemm.transform_weights_for_mega_moe(
            make_npu_fp4((24,4608,5120),20000+rank),make_npu_fp4((24,5120,2304),21000+rank))
        shared=deep_gemm.transform_weights_for_mega_moe(make_npu_fp8((4608,5120),24000),make_npu_fp8((5120,2304),25000))
        config=(384,256,6,5120,2304,1)
        with DispatchDomain(group,ROOT/'tilexr-install-loader-compat',ROOT/'TileXR/include',config,40,True,
                            clock_align=True,lead_us=200000,allocation_capacity=256) as domain:
            views=domain.slice_inputs(domain.handle)
            timing=TileXRTiming(domain,SimpleNamespace(timer_dir=None,op_mode='full'),rank,(*config,10.0),weights,shared,256)
            references={};verified_alignments=0

            def aligned_call(label,output,*,stats=None,urma=True,events=None):
                nonlocal verified_alignments
                with domain.clock.launch(label) as (info,align_before):
                    def before():
                        align_before()
                        if events is not None:events[0].record()
                    timing.raw_full(output,stats,urma,before=before)
                    if events is not None:events[1].record();events[1].synchronize()
                verified_alignments+=1
                return dict(info)

            row['stage']='correctness';save()
            for index,seed in enumerate((0,1,0)):
                x,sf=make_npu_fp8((256,5120),22000+seed+rank)
                routes,scores=make_topk(256,6,384,23000+seed+rank,routing='balanced',routing_seed=seed,num_ranks=16,rank_idx=rank)
                for destination,value in zip(views[:4],(x,sf,routes,scores)):destination[:256].copy_(value)
                output=torch.full((256,5120),float('nan'),device='npu',dtype=torch.bfloat16)
                stats=torch.zeros(24,device='npu',dtype=torch.int32)
                torch.npu.synchronize();domain.control.barrier()
                aligned_call(f'correctness/{index}/urma',output,stats=stats)
                actual=output.clone();torch.npu.synchronize()
                assert bool(torch.isfinite(actual).all().item()),'non-finite URMA output'
                reference=torch.full_like(output,float('nan'));domain.control.barrier()
                aligned_call(f'correctness/{index}/mte',reference,urma=False)
                assert bool(torch.isfinite(reference).all().item()),'non-finite MTE reference'
                assert torch.equal(actual.view(torch.int16),reference.view(torch.int16)),'URMA/MTE output mismatch'
                if seed in references:assert torch.equal(actual.view(torch.int16),references[seed]),'repeated seed output differs'
                else:references[seed]=actual.view(torch.int16).clone()
                counts=torch.bincount(routes.cpu().flatten(),minlength=384).to(dtype=torch.int32)
                domain.control.all_reduce(counts)
                assert torch.equal(stats.cpu(),counts.reshape(16,24)[rank]),'expert counts mismatch'
            row['correctness']=dict(rounds=3,finite_output='PASS',repeated_output='PASS',mte_reference='PASS',expert_counts='PASS')
            row['stage']='warmups';save()
            for iteration in range(50):
                domain.control.barrier();aligned_call(f'warmup/{iteration+1}',output);torch.npu.synchronize()
            row['stage']='measure';save()
            starts=[torch.npu.Event(enable_timing=True) for _ in range(50)];ends=[torch.npu.Event(enable_timing=True) for _ in range(50)]
            durations=[];clock_samples=[]
            for iteration in range(50):
                domain.control.barrier()
                info=aligned_call(f'measure/{iteration+1}',output,events=(starts[iteration],ends[iteration]))
                elapsed=starts[iteration].elapsed_time(ends[iteration])*1000
                assert 0<elapsed<1000000,elapsed
                durations.append(elapsed);clock_samples.append(info)
            assert bool(torch.isfinite(output).all().item())
            assert torch.equal(output.view(torch.int16),references[0]),'measured output differs'
            assert verified_alignments==106
            row.update(durations_us=durations,clock_samples=clock_samples,clock_alignment_checks='PASS',
                       verified_aligned_launches=verified_alignments,clock_alignment_wait_in_event=False,
                       max_measured_release_skew_us=max(i['release_skew_cycles'] for i in clock_samples)/CYCLES_PER_US,
                       max_calibration_error_bound_us=max(i['error_bound_cycles'] for i in clock_samples)/CYCLES_PER_US,
                       output_verified_after_measurement=True,validation_control=domain.control.backend)
            # Drop borrowed views and helpers before the SDK owner closes its allocation.
            views=destination=timing=None
        row.update(pass_=True,stage='complete',cleanup_completed=True);save();return 0
    except Exception as exc:
        row.update(error_type=type(exc).__name__,error=str(exc)[-1800:]);save();raise


if __name__=='__main__':raise SystemExit(main())
