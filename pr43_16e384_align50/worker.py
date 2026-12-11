"""Unchanged PR43 public API with stock device-clock alignment and 50/50 Event sampling."""
from datetime import timedelta
import json
import os
from pathlib import Path
import sys

import torch
import torch_npu
import torch.distributed as dist

TASK=Path(__file__).parent
sys.path.insert(0,str(TASK/'snapshot/tests'))
from test_mega_moe import MegaMoECase
from deep_gemm.mega.clock_align import ClockAlign
from deep_gemm.mega.timer import CYCLES_PER_US


def main():
    rank,local=int(os.environ['RANK']),int(os.environ['LOCAL_RANK'])
    result_path=TASK/'results'/os.environ['PR43_RUN_ID']/f'rank{rank:04d}.json'
    result_path.parent.mkdir(parents=True,exist_ok=True)
    row=dict(rank=rank,local_rank=local,pass_=False,stage='init_dist',
             commit='44dfea92e124bcd95e069de3ae3a17e378abcf15',pr_source_modified=False,
             dispatch='native-mte',combine='native-urma-v0-packed4',timer=False,
             clock_alignment=True,clock_align_lead_us=200000,warmups=50,iterations=50)
    def save():result_path.write_text(json.dumps(row,indent=2))
    save()
    try:
        torch.npu.set_device(local)
        torch.set_default_dtype(torch.bfloat16);torch.set_default_device('npu')
        dist.init_process_group('hccl',timeout=timedelta(seconds=150))
        group=dist.distributed_c10d._get_default_group();assert group.size()==16
        dist.all_reduce(torch.ones(1,device='npu',dtype=torch.float32));torch.npu.synchronize()
        control=dist.new_group(backend='gloo',timeout=timedelta(seconds=150))
        row['stage']='create_case';save()
        case=MegaMoECase(group,5120,2304,384,6,256,num_shared_experts=1,
                        activation_clamp=10.0,with_baseline=False,rms_norm=False,routing='balanced')
        case.buffer.prepare_combine_urma([r//8 for r in range(16)])
        case.combine_urma=True
        row['stage']='create_clock_alignment';save()
        clock=ClockAlign(group,200000)
        verified_alignments=0

        def aligned_call(label,*,stats=None,out=None,urma=True,events=None):
            nonlocal verified_alignments
            with clock.launch(label) as (info,align_before):
                def before():
                    align_before()
                    # Both Events enclose the fused call only; sleep-until is queued before start.
                    if events is not None:events[0].record()
                output=case.run_fused(stats,out=out,low_latency=True,combine_urma=urma,before_launch=before)
                if events is not None:
                    events[1].record();events[1].synchronize()
            # The stock context checks calibration and verifies every rank met the shared deadline.
            verified_alignments+=1
            return output,dict(info)

        row['stage']='correctness';save()
        references={}
        for index,seed in enumerate((0,1,0)):
            case.create_inputs(256,seed_offset=seed);case.y.fill_(float('nan'))
            stats=torch.zeros(24,device='npu',dtype=torch.int32)
            torch.npu.synchronize();dist.barrier(group=control)
            output,_=aligned_call(f'correctness/{index}/urma',stats=stats)
            output=output.clone();torch.npu.synchronize()
            assert bool(torch.isfinite(output).all().item()),'non-finite URMA output'
            reference=torch.full_like(output,float('nan'))
            dist.barrier(group=control)
            aligned_call(f'correctness/{index}/mte',out=reference,urma=False)
            torch.npu.synchronize()
            assert bool(torch.isfinite(reference).all().item()),'non-finite MTE reference'
            assert torch.equal(output.view(torch.int16),reference.view(torch.int16)),'URMA/MTE output mismatch'
            if seed in references:
                assert torch.equal(output.view(torch.int16),references[seed]),'repeated seed output differs'
            else:references[seed]=output.view(torch.int16).clone()
            counts=torch.bincount(case.topk_idx.flatten(),minlength=384).to(dtype=torch.int32)
            dist.all_reduce(counts,group=group)
            assert torch.equal(stats,counts.reshape(16,24)[rank]),'expert counts mismatch'
        row['correctness']=dict(rounds=3,finite_output='PASS',repeated_output='PASS',mte_reference='PASS',expert_counts='PASS')
        row['stage']='warmups';save()
        for iteration in range(50):
            dist.barrier(group=control)
            aligned_call(f'warmup/{iteration+1}')
            torch.npu.synchronize()
        row['stage']='measure';save()
        starts=[torch.npu.Event(enable_timing=True) for _ in range(50)]
        ends=[torch.npu.Event(enable_timing=True) for _ in range(50)]
        durations=[];clock_samples=[]
        for iteration in range(50):
            dist.barrier(group=control)
            _,info=aligned_call(f'measure/{iteration+1}',events=(starts[iteration],ends[iteration]))
            elapsed=starts[iteration].elapsed_time(ends[iteration])*1000
            assert 0<elapsed<1000000,elapsed
            durations.append(elapsed);clock_samples.append(info)
        assert bool(torch.isfinite(case.y).all().item())
        assert torch.equal(case.y.view(torch.int16),references[0]),'measured output differs'
        assert verified_alignments==106
        row.update(pass_=True,stage='complete',durations_us=durations,clock_samples=clock_samples,
                   clock_alignment_checks='PASS',verified_aligned_launches=verified_alignments,
                   max_measured_release_skew_us=max(i['release_skew_cycles'] for i in clock_samples)/CYCLES_PER_US,
                   max_calibration_error_bound_us=max(i['error_bound_cycles'] for i in clock_samples)/CYCLES_PER_US,
                   clock_alignment_wait_in_event=False,output_verified_after_measurement=True)
        save();dist.barrier(group=control)
        case.destroy();dist.destroy_process_group(control);dist.destroy_process_group()
        return 0
    except Exception as exc:
        row.update(error_type=type(exc).__name__,error=str(exc)[-1800:]);save();raise


if __name__=='__main__':raise SystemExit(main())
