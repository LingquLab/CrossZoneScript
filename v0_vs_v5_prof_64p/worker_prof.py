"""64P BS256 profiling worker for M128 V0 (409f609) and dual-group V5 (4294409) with local per-rank trace export."""
import argparse
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import zipfile

RUNTIME = Path(__file__).resolve().parent
ROOT = RUNTIME.parent
BRANCH_ROOTS = {
    'm128_v0': Path('/dev/shm/bs256-v5-vs-v0-profile64-20261216/m128_v0'),
    'dual_v5': Path('/dev/shm/dual-v5-4294409-64p-bs256-20261217/dual_v5'),
}

p = argparse.ArgumentParser()
p.add_argument('branch', choices=['m128_v0', 'dual_v5'])
p.add_argument('run_id')
args = p.parse_args()

task = BRANCH_ROOTS[args.branch]
snapshot = task / 'snapshot'
sys.path.insert(0, str(snapshot))
sys.path.insert(0, str(snapshot / 'tests'))
sys.path.insert(0, str(RUNTIME))

import torch
import torch_npu
import torch.distributed as dist
import deep_gemm
from test_mega_moe import MegaMoECase
from deep_gemm.mega.clock_align import ClockAlign
from deep_gemm.mega import timer as timing
from profile_analysis import summarize

WORLD = 64
NUM_EXPERTS = 384
EXPERTS_PER_RANK = 6
BS = 256
TOPK = 6


def main():
    rank = int(os.environ['RANK'])
    local = int(os.environ['LOCAL_RANK'])
    output = ROOT / 'results' / args.run_id
    output.mkdir(parents=True, exist_ok=True)
    record_path = output / f'rank{rank:04d}.json'
    commit = json.loads((snapshot / 'source-manifest.json').read_text())['commit']
    use_v5 = (args.branch == 'dual_v5')

    row = dict(
        rank=rank, local_rank=local, branch=args.branch, commit=commit,
        bs=BS, mode='profile', pass_=False, stage='init_dist',
        world=WORLD, num_experts=NUM_EXPERTS, experts_per_rank=EXPERTS_PER_RANK,
        hidden=5120, intermediate_hidden=2304, topk=TOPK, shared_experts=1,
        activation_clamp=10, routing='balanced',
        dispatch='native-mte', dispatch_urma=False,
        combine='urma-v5' if use_v5 else 'urma-v0',
        combine_urma=True, union_sync='v5' if use_v5 else None,
        timer=True, profiling_retention='fast_p50_slowest_only',
        warmups=50, iterations=50,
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
        assert group.size() == WORLD
        assert deep_gemm.get_npu_arch() == 3510
        dist.all_reduce(torch.ones(1, device='npu', dtype=torch.float32))
        torch.npu.synchronize()
        control = dist.new_group(backend='gloo', timeout=timedelta(seconds=180))

        row['stage'] = 'create_case'
        save()
        rank_hosts = [r // 8 for r in range(WORLD)]
        if use_v5:
            base = deep_gemm.SymmBuffer(
                group, NUM_EXPERTS, BS, TOPK, 5120, 2304,
                num_shared_experts=1,
                union_sync='v5',
                union_port_ids=rank_hosts,
                dispatch_urma_write=False,
            )
            base.prepare_combine_urma(rank_hosts)
            case = MegaMoECase(
                group, 5120, 2304, NUM_EXPERTS, TOPK, BS,
                num_shared_experts=1, activation_clamp=10.0,
                with_baseline=False, base=base, rms_norm=False, routing='balanced',
            )
            assert not case.buffer.dispatch_urma_write and case.buffer._union_sync_mode == 5
        else:
            case = MegaMoECase(
                group, 5120, 2304, NUM_EXPERTS, TOPK, BS,
                num_shared_experts=1, activation_clamp=10.0,
                with_baseline=False, rms_norm=False, routing='balanced',
            )
            assert not case.buffer.dispatch_urma_write and case.buffer._union_sync_mode == 0
            case.buffer.prepare_combine_urma(rank_hosts)
        case.combine_urma = True

        clock = ClockAlign(group, 200000)
        timer = timing.allocate_timer('npu')
        launches = 0

        def call(label, *, stats=None, out=None, urma=True, active_timer=None, events=None):
            nonlocal launches
            with clock.launch(label) as (info, align):
                def before():
                    align()
                    if events:
                        events[0].record()
                y = case.run_fused(
                    cumulative_local_expert_recv_stats=stats,
                    out=out, low_latency=True, combine_urma=urma,
                    timer=active_timer, before_launch=before,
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
            case.create_inputs(BS, seed_offset=seed)
            case.y.fill_(float('nan'))
            stats = torch.zeros(EXPERTS_PER_RANK, device='npu', dtype=torch.int32)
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
            counts = torch.bincount(case.topk_idx.flatten(), minlength=NUM_EXPERTS).to(dtype=torch.int32)
            dist.all_reduce(counts, group=group)
            assert torch.equal(stats, counts.reshape(WORLD, EXPERTS_PER_RANK)[rank]), 'Expert counts mismatch'

        row['correctness'] = dict(
            rounds=3, finite_output='PASS', repeated_output='PASS',
            mte_reference='PASS', expert_counts='PASS',
        )
        row['stage'] = 'warmups'
        save()
        for i in range(50):
            dist.barrier(group=control)
            call(f'warmup/{i + 1}', active_timer=timer)
            torch.npu.synchronize()

        row['stage'] = 'measure'
        save()
        starts = [torch.npu.Event(enable_timing=True) for _ in range(50)]
        ends = [torch.npu.Event(enable_timing=True) for _ in range(50)]
        durations = []
        samples = []
        fixed = []
        for i in range(50):
            dist.barrier(group=control)
            _, info = call(f'measure/{i + 1}', active_timer=timer, events=(starts[i], ends[i]))
            elapsed = starts[i].elapsed_time(ends[i]) * 1000.0
            assert 0 < elapsed < 1000000
            durations.append(elapsed)
            samples.append(info)
            leading = timer[:timing.N_CORE_COUNT * timing.COUNTERS_PER_CORE].view(
                timing.N_CORE_COUNT, timing.COUNTERS_PER_CORE
            )[:, :2 * len(timing.FIXED_NAMES)].cpu().tolist()
            values = {}
            for j, name in enumerate(timing.FIXED_NAMES):
                spans = [(line[2 * j], line[2 * j + 1]) for line in leading if 0 < line[2 * j] <= line[2 * j + 1]]
                if spans:
                    values[name] = dict(
                        envelope_us=(max(b for a, b in spans) - min(a for a, b in spans)) / 1000.0,
                        max_lane_us=max(b - a for a, b in spans) / 1000.0,
                    )
            fixed.append(values)

        assert bool(torch.isfinite(case.y).all().item()) and torch.equal(case.y.view(torch.int16), references[0]), (
            'Measured output differs from reference'
        )
        assert launches == 106
        row.update(
            durations_us=durations,
            mean_duration_us=round(statistics.mean(durations), 3),
            clock_samples=samples,
            verified_aligned_launches=launches,
            max_measured_release_skew_us=max(i['release_skew_cycles'] for i in samples) / timing.CYCLES_PER_US,
            max_calibration_error_bound_us=max(i['error_bound_cycles'] for i in samples) / timing.CYCLES_PER_US,
            output_verified_after_measurement=True,
        )

        row['stage'] = 'export_profile'
        save()
        raw = timer.cpu().numpy()
        protocol, events = timing._decode(raw, rank)
        assert protocol == timing.TIMER_PROTOCOL_VERSION, f'Unexpected timer protocol {protocol}'
        profile = summarize(events)
        profile.update(
            timer_protocol=protocol,
            trace_iteration=50,
            event_duration_us=round(durations[-1], 3),
            event_outside_native_timer_us=round(durations[-1] - profile['kernel_span_us'], 3),
        )
        fixed_50 = {}
        for fam in ['KERNEL_TIMING', 'AIV_METADATA', 'AIC_METADATA_WAIT', 'AIC_END_SYNC',
                    'AIV_FINAL_CROSS_RANK_WAIT', 'AIV_OUTPUT_SYNC', 'AIV_FINAL_REDUCE_POLL']:
            vals_max = [rnd[fam]['max_lane_us'] for rnd in fixed if fam in rnd]
            vals_env = [rnd[fam]['envelope_us'] for rnd in fixed if fam in rnd]
            if vals_max:
                fixed_50[fam] = dict(
                    mean_max_lane_us=round(statistics.mean(vals_max), 3),
                    mean_envelope_us=round(statistics.mean(vals_env), 3),
                    rounds=len(vals_max),
                )
        trace = output / 'traces'
        trace.mkdir(exist_ok=True)
        count = timing.export_trace(raw, trace, rank=rank, clock_alignment=samples[-1])
        assert count > 0
        archive = trace / f'rank{rank:04d}_profile.zip'
        with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=3) as z:
            for suffix in ('json', 'csv'):
                path = trace / f'rank{rank:04d}_timer.{suffix}'
                z.write(path, arcname=path.name)
                path.unlink()
        row.update(
            profile=profile,
            fixed_timer_50_rounds=fixed_50,
            trace_zip=str(archive),
            trace_zip_bytes=archive.stat().st_size,
            trace_zip_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
            trace_events=count,
        )
        del raw, events

        row.update(stage='complete', pass_=True)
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
