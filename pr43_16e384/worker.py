"""External Event harness for unchanged PR43 public APIs; compilation is forbidden."""
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
import time

import torch
import torch_npu
import torch.distributed as dist

TASK = Path(__file__).parent
sys.path.insert(0, str(TASK / 'snapshot/tests'))
from test_mega_moe import MegaMoECase


def main():
    rank, local = int(os.environ['RANK']), int(os.environ['LOCAL_RANK'])
    result_path = TASK / 'results' / os.environ['PR43_RUN_ID'] / f'rank{rank:04d}.json'
    result_path.parent.mkdir(parents=True, exist_ok=True)
    row = dict(rank=rank, local_rank=local, pass_=False, stage='init_dist',
               commit='44dfea92e124bcd95e069de3ae3a17e378abcf15', pr_source_modified=False,
               dispatch='native-mte', combine='native-urma-v0-packed4', timer=False, clock_alignment=False)
    def save():
        result_path.write_text(json.dumps(row, indent=2))
    save()
    try:
        torch.npu.set_device(local)
        torch.set_default_dtype(torch.bfloat16)
        torch.set_default_device('npu')
        dist.init_process_group('hccl', timeout=timedelta(seconds=150))
        group = dist.distributed_c10d._get_default_group()
        assert group.size() == 16
        # Materialize the HCCL communicator before asking SymmBuffer for its comm name.
        dist.all_reduce(torch.ones(1, device='npu', dtype=torch.float32))
        torch.npu.synchronize()
        control = dist.new_group(backend='gloo', timeout=timedelta(seconds=150))
        row['stage'] = 'create_case'; save()
        case = MegaMoECase(group, 5120, 2304, 384, 6, 256,
                           num_shared_experts=1, activation_clamp=10.0,
                           with_baseline=False, rms_norm=False, routing='balanced')
        row['stage'] = 'prepare_urma'; save()
        case.buffer.prepare_combine_urma([r // 8 for r in range(16)])
        case.combine_urma = True
        row['stage'] = 'correctness'; save()
        references = {}
        for seed in (0, 1, 0):
            case.create_inputs(256, seed_offset=seed)
            case.y.fill_(float('nan'))
            stats = torch.zeros(24, device='npu', dtype=torch.int32)
            torch.npu.synchronize(); dist.barrier(group=control)
            output = case.run_fused(stats, low_latency=True, combine_urma=True).clone()
            torch.npu.synchronize()
            assert bool(torch.isfinite(output).all().item()), 'non-finite URMA output'
            ref = torch.full_like(output, float('nan'))
            dist.barrier(group=control)
            case.run_fused(out=ref, low_latency=True, combine_urma=False)
            torch.npu.synchronize()
            assert bool(torch.isfinite(ref).all().item()), 'non-finite MTE reference'
            assert torch.equal(output.view(torch.int16), ref.view(torch.int16)), 'URMA/MTE output mismatch'
            if seed in references:
                assert torch.equal(output.view(torch.int16), references[seed]), 'repeated seed output differs'
            else:
                references[seed] = output.view(torch.int16).clone()
            counts = torch.bincount(case.topk_idx.flatten(), minlength=384).to(dtype=torch.int32)
            dist.all_reduce(counts, group=group)
            expected = counts.reshape(16, 24)[rank]
            assert torch.equal(stats, expected), 'expert counts mismatch'
        row['correctness'] = dict(rounds=3, finite_output='PASS', repeated_output='PASS',
                                  mte_reference='PASS', expert_counts='PASS')
        row['stage'] = 'warmups'; save()
        # The last correctness seed is zero, matching previous Event benchmarks.
        for _ in range(10):
            dist.barrier(group=control)
            case.run_fused(low_latency=True, combine_urma=True)
            torch.npu.synchronize()
        row['stage'] = 'measure'; save()
        starts = [torch.npu.Event(enable_timing=True) for _ in range(30)]
        ends = [torch.npu.Event(enable_timing=True) for _ in range(30)]
        durations = []
        for iteration in range(30):
            dist.barrier(group=control)
            case.run_fused(low_latency=True, combine_urma=True,
                           before_launch=starts[iteration].record)
            ends[iteration].record()
            ends[iteration].synchronize()
            elapsed = starts[iteration].elapsed_time(ends[iteration]) * 1000
            assert 0 < elapsed < 1000000, elapsed
            durations.append(elapsed)
        assert bool(torch.isfinite(case.y).all().item())
        assert torch.equal(case.y.view(torch.int16), references[0]), 'measured output differs'
        row.update(pass_=True, stage='complete', durations_us=durations,
                   warmups=10, iterations=30, output_verified_after_measurement=True)
        save()
        dist.barrier(group=control)
        case.destroy()
        dist.destroy_process_group(control)
        dist.destroy_process_group()
        return 0
    except Exception as exc:
        row.update(error_type=type(exc).__name__, error=str(exc)[-1800:])
        save()
        raise


if __name__ == '__main__':
    raise SystemExit(main())
