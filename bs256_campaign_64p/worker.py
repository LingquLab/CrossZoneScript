"""64P MegaMoE BS256 baseline worker supporting both m128_v0 (V0) and dual_v5 (POD Union V5)."""
import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
import sys

RUNTIME = Path(__file__).resolve().parent
ROOT = RUNTIME.parent

p = argparse.ArgumentParser()
p.add_argument('branch', choices=['m128_v0', 'dual_v5'])
p.add_argument('bs', type=int, choices=[256])
p.add_argument('mode', choices=['baseline'])
p.add_argument('run_id')
args = p.parse_args()

task = ROOT / args.branch
snapshot = task / 'snapshot'
sys.path.insert(0, str(snapshot))
sys.path.insert(0, str(snapshot / 'tests'))

import torch
import torch_npu
import torch.distributed as dist
import deep_gemm
from test_mega_moe import MegaMoECase
from deep_gemm.mega.clock_align import ClockAlign
from deep_gemm.mega import timer as timing


def main():
    rank = int(os.environ['RANK'])
    local = int(os.environ['LOCAL_RANK'])
    output = ROOT / 'results' / args.run_id
    output.mkdir(parents=True, exist_ok=True)
    record_path = output / f'rank{rank:04d}.json'
    commit = json.loads((snapshot / 'source-manifest.json').read_text())['commit']
    use_v5 = args.branch == 'dual_v5'
    row = dict(
        rank=rank, local_rank=local, branch=args.branch, commit=commit,
        bs=args.bs, mode=args.mode, pass_=False, stage='init_dist',
        world=64, num_experts=384, experts_per_rank=6,
        hidden=5120, intermediate_hidden=2304, topk=6, shared_experts=1,
        activation_clamp=10, routing='balanced',
        dispatch='native-mte', dispatch_urma=False,
        combine='urma-v5' if use_v5 else 'urma-v0',
        union_sync='v5' if use_v5 else None,
        timer=False, warmups=50, iterations=50,
        clock_alignment=True, clock_align_lead_us=200000,
        clock_alignment_wait_in_event=False, runtime_jit_compilation=False,
    )

    def save():
        record_path.write_text(json.dumps(row, indent=2))

    save()
    try:
        torch.npu.set_device(local)
        torch.set_default_dtype(torch.bfloat16)
        torch.set_default_device('npu')
        dist.init_process_group('hccl', timeout=timedelta(seconds=180))
        group = dist.distributed_c10d._get_default_group()
        assert group.size() == 64, f'Expected world=64, got {group.size()}'
        assert deep_gemm.get_npu_arch() == 3510, 'Offline target does not match runtime NPU arch'
        dist.all_reduce(torch.ones(1, device='npu', dtype=torch.float32))
        torch.npu.synchronize()
        control = dist.new_group(backend='gloo', timeout=timedelta(seconds=180))

        row['stage'] = 'create_case'
        save()
        rank_hosts = [r // 8 for r in range(64)]
        if use_v5:
            base = deep_gemm.SymmBuffer(
                group, 384, args.bs, 6, 5120, 2304,
                num_shared_experts=1,
                union_sync='v5',
                union_port_ids=rank_hosts,
                dispatch_urma_write=False,
            )
            base.prepare_combine_urma(rank_hosts)
            case = MegaMoECase(
                group, 5120, 2304, 384, 6, args.bs,
                num_shared_experts=1, activation_clamp=10.0,
                with_baseline=False, base=base, rms_norm=False, routing='balanced',
            )
            assert not case.buffer.dispatch_urma_write and case.buffer._union_sync_mode == 5
        else:
            case = MegaMoECase(
                group, 5120, 2304, 384, 6, args.bs,
                num_shared_experts=1, activation_clamp=10.0,
                with_baseline=False, rms_norm=False, routing='balanced',
            )
            assert not case.buffer.dispatch_urma_write and case.buffer._union_sync_mode == 0
            case.buffer.prepare_combine_urma(rank_hosts)
        case.combine_urma = True

        clock = ClockAlign(group, 200000)
        launches = 0

        def call(label, *, stats=None, out=None, urma=True, events=None):
            nonlocal launches
            with clock.launch(label) as (info, align):
                def before():
                    align()
                    if events:
                        events[0].record()
                y = case.run_fused(
                    cumulative_local_expert_recv_stats=stats,
                    out=out, low_latency=True, combine_urma=urma,
                    timer=None, before_launch=before,
                )
                if events:
                    events[1].record()
                    events[1].synchronize()
            launches += 1
            return y, dict(info)

        row['stage'] = 'correctness'
        save()
        references = {}
        for index, seed in enumerate([0, 1, 0]):
            case.create_inputs(args.bs, seed_offset=seed)
            case.y.fill_(float('nan'))
            stats = torch.zeros(6, device='npu', dtype=torch.int32)
            torch.npu.synchronize()
            dist.barrier(group=control)
            y, _ = call(f'correctness/{index}/urma', stats=stats)
            y = y.clone()
            torch.npu.synchronize()
            assert bool(torch.isfinite(y).all().item()), 'Non-finite URMA output'
            ref = torch.full_like(y, float('nan'))
            dist.barrier(group=control)
            call(f'correctness/{index}/mte', out=ref, urma=False)
            torch.npu.synchronize()
            assert bool(torch.isfinite(ref).all().item()) and torch.equal(y.view(torch.int16), ref.view(torch.int16)), (
                'URMA/MTE reference mismatch'
            )
            if seed in references:
                assert torch.equal(y.view(torch.int16), references[seed]), 'Repeated output differs'
            else:
                references[seed] = y.view(torch.int16).clone()
            counts = torch.bincount(case.topk_idx.flatten(), minlength=384).to(dtype=torch.int32)
            dist.all_reduce(counts, group=group)
            assert torch.equal(stats, counts.reshape(64, 6)[rank]), 'Expert counts mismatch'

        row['correctness'] = dict(
            rounds=3, finite_output='PASS', repeated_output='PASS',
            mte_reference='PASS', expert_counts='PASS',
        )
        row['stage'] = 'warmups'
        save()
        for i in range(50):
            dist.barrier(group=control)
            call(f'warmup/{i + 1}')
            torch.npu.synchronize()

        row['stage'] = 'measure'
        save()
        starts = [torch.npu.Event(enable_timing=True) for _ in range(50)]
        ends = [torch.npu.Event(enable_timing=True) for _ in range(50)]
        durations = []
        samples = []
        for i in range(50):
            dist.barrier(group=control)
            _, info = call(f'measure/{i + 1}', events=(starts[i], ends[i]))
            elapsed = starts[i].elapsed_time(ends[i]) * 1000.0
            assert 0 < elapsed < 1000000, f'Unexpected elapsed_us={elapsed}'
            durations.append(elapsed)
            samples.append(info)

        assert bool(torch.isfinite(case.y).all().item()) and torch.equal(case.y.view(torch.int16), references[0]), (
            'Measured output differs from reference'
        )
        assert launches == 106, f'Expected 106 launches, got {launches}'
        row.update(
            durations_us=durations,
            clock_samples=samples,
            verified_aligned_launches=launches,
            max_measured_release_skew_us=max(i['release_skew_cycles'] for i in samples) / timing.CYCLES_PER_US,
            max_calibration_error_bound_us=max(i['error_bound_cycles'] for i in samples) / timing.CYCLES_PER_US,
            output_verified_after_measurement=True,
            stage='complete',
            pass_=True,
        )
        save()
        dist.barrier(group=control)
        case.destroy()
        dist.destroy_process_group(control)
        dist.destroy_process_group()
        return 0
    except Exception as exc:
        row.update(error_type=type(exc).__name__, error=str(exc)[-1400:])
        save()
        raise


if __name__ == '__main__':
    raise SystemExit(main())
