"""Diagnose strict numerical repeatability and continuous EP64 execution.

Launch through torchrun on eight nodes with eight workers each. All setup,
correctness, timer export and clock calibration are outside the measured window.
"""
from contextlib import nullcontext
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import sys

import torch
import torch_npu
import torch.distributed as dist

ROOT = Path(os.environ["MEGAMOE_RUN_ROOT"])
SOURCE = ROOT.parent / "runtime/source"
OUT = ROOT / "results"
sys.path[:0] = [str(SOURCE), str(SOURCE / "tests")]


def main():
    rank, local = int(os.environ["RANK"]), int(os.environ["LOCAL_RANK"])
    torch.npu.set_device(local)
    dist.init_process_group("hccl", timeout=timedelta(seconds=600), device_id=torch.device(f"npu:{local}"))
    group = dist.group.WORLD
    assert group.size() == 64
    # Match the successful minimum diagnostic before registering AIV channels.
    print(json.dumps(dict(rank=rank,stage="initial_allreduce_begin")),flush=True)
    initial_collective = torch.ones((1,), dtype=torch.float32, device=f"npu:{local}")
    dist.all_reduce(initial_collective, group=group)
    torch.npu.synchronize()
    assert initial_collective.item() == 64
    print(json.dumps(dict(rank=rank,stage="initial_allreduce_pass")),flush=True)
    import deep_gemm as dg
    from deep_gemm.mega.clock_align import ClockAlign
    from deep_gemm.mega.timer import allocate_timer, export_trace
    from test_mega_moe import MegaMoECase, check_output, REFERENCE_DIFF_THRESHOLD
    from utils import calc_diff

    directory = OUT / f"rank{rank:04d}"
    directory.mkdir(parents=True, exist_ok=True)

    def stage(name, **details):
        print(json.dumps(dict(rank=rank, stage=name, **details)), flush=True)

    loaded_communication_libraries = sorted({line.split()[-1] for line in Path("/proc/self/maps").read_text().splitlines()
                                             if any(name in line for name in ("libhccl", "libhcomm"))})
    comparisons = []
    def measure(label, output, expected):
        actual, ref = output.float(), expected.float()
        finite = bool(torch.isfinite(actual).all().item())
        scores = ((actual - ref).square().sum(dim=1) /
                  (actual.square() + ref.square()).sum(dim=1).clamp_min(1e-30))
        values, indices = scores.topk(8)
        worst = int(indices[0].item())
        delta = (actual[worst] - ref[worst]).abs()
        channel_ids = delta.topk(4).indices
        global_diff = float(calc_diff(actual, ref))
        max_diff = float(values[0].item())
        row = dict(label=label, global_diff=global_diff, max_token_diff=max_diff,
                   threshold=REFERENCE_DIFF_THRESHOLD, finite=finite,
                   failed_tokens=int((scores >= REFERENCE_DIFF_THRESHOLD).sum().item()),
                   worst_tokens=indices.cpu().tolist(), worst_scores=values.cpu().tolist(),
                   worst_token=worst, channels=channel_ids.cpu().tolist(),
                   actual_values=actual[worst, channel_ids].cpu().tolist(),
                   reference_values=ref[worst, channel_ids].cpu().tolist(),
                   pass_check=finite and global_diff < REFERENCE_DIFF_THRESHOLD and max_diff < REFERENCE_DIFF_THRESHOLD)
        comparisons.append(row)
        return row

    def agree(label, ok):
        statuses = clock._gather((int(ok),))
        failed = [peer for peer, (passed,) in enumerate(statuses) if not passed]
        (directory / (label + '.json')).write_text(json.dumps(dict(
            status='FAIL' if failed else 'PASS', failed_ranks=failed,
            comparisons=comparisons, native_reference_is_independent_math=False), indent=2))
        if failed:
            raise RuntimeError(f'{label}: strict numerical validation failed on ranks {failed}; all ranks stop before further collectives')

    stage("prepare_reference", pid=os.getpid(), libraries=loaded_communication_libraries)
    native = dg.SymmBuffer(group, 384, 1024, 6, 5120, 2304, num_shared_experts=1)
    stage("clock_validation_begin")
    clock = ClockAlign(group, 200000)
    dg._C._clock_align_sleep_until(0, clock.release)
    warm_cycles = clock.release.cpu().tolist()
    assert min(warm_cycles) > 0 and warm_cycles[1] >= warm_cycles[0]
    clock_checks = []
    for repeat in range(3):
        with clock.launch(f"64P standard clock validation {repeat}") as (clock_info, release):
            release()
        clock_checks.append(dict(clock_info))
    (directory / "clock_validation.json").write_text(json.dumps(clock_checks, indent=2))
    stage("clock_validation_pass", repetitions=3)

    case = MegaMoECase(group, 5120, 2304, 384, 6, 1024, 1,
                      with_baseline=False, base=native, routing="balanced")
    case.create_inputs(1024)
    native_view = case.buffer
    dg._C.set_dry_run(True)
    case.run_fused(use_rms_norm=False, low_latency=True)
    dg._C.set_dry_run(False)
    dist.barrier(group)
    case.run_fused(use_rms_norm=False, low_latency=True)
    torch.npu.synchronize()
    reference = case.y.clone()
    for repeat in range(2):
        case.run_fused(use_rms_norm=False, low_latency=True)
        torch.npu.synchronize()
        measure(f'native_repeat_{repeat}_vs_native_reference', case.y, reference)
    stage("prepare_urma")
    base = dg.SymmBuffer(group, 384, 1024, 6, 5120, 2304,
                         num_shared_experts=1, dispatch_urma_write=False)
    base.prepare_combine_urma([r // 8 for r in range(64)])
    case.buffer = dg.SymmBuffer(group, 384, 1024, 6, 5120, 2304,
                                num_shared_experts=1, base=base)
    assert not case.buffer.dispatch_urma_write and case.buffer._union_port_ids is None
    case.combine_urma = True
    urma_view = case.buffer
    case.create_inputs(1024)
    timer = allocate_timer(case.y.device)
    padding = torch.empty((20000, 30000), dtype=torch.bfloat16, device=case.y.device)
    padding.fill_(0.125)
    padding_out = torch.empty_like(padding)
    allreduce = torch.ones((1,), dtype=torch.float32, device=case.y.device)
    stage("compile_urma")
    dg._C.set_dry_run(True)
    case.run_fused(use_rms_norm=False, low_latency=True)
    case.run_fused(use_rms_norm=False, low_latency=True, timer=timer)
    dg._C.set_dry_run(False)
    dist.barrier(group)
    stage("warmup_urma")
    first_urma = None
    for repeat in range(3):
        case.run_fused(use_rms_norm=False, low_latency=True)
        torch.npu.synchronize()
        metrics = measure(f'mte_dispatch_urma_combine_repeat_{repeat}_vs_native_reference', case.y, reference)
        metrics['worst_token_routes'] = case.topk_idx[metrics['worst_token']].cpu().tolist()
        if first_urma is None:
            first_urma = case.y.clone()
        else:
            measure(f'mte_dispatch_urma_combine_repeat_{repeat}_vs_first_urma', case.y, first_urma)
    agree('numerical_comparisons', all(row['pass_check'] for row in comparisons))
    (directory / "correctness.json").write_text(json.dumps(dict(
        status='PASS', threshold=REFERENCE_DIFF_THRESHOLD,
        reference='same weights/inputs; native MTE fused; repeated native and URMA comparisons',
        independent_math_reference=False), indent=2))
    stage('collective_correctness_pass')
    # Ensure exp kernel initialization is outside the submitted sequence too.
    torch.exp(padding, out=padding_out)
    torch.npu.synchronize()
    headers = {str(p.relative_to(SOURCE)): hashlib.sha256(p.read_bytes()).hexdigest()
               for p in (SOURCE / "deep_gemm/include").rglob("*.hpp")}
    metadata = dict(
        initial_collective="single-element float32 AllReduce plus synchronize before SymmBuffer; outside profiler", runtime_root=os.environ["ASCEND_HOME_PATH"],
        revision="8437522b3f29e1883c97861ee0c14990bb8da20a", rank=rank,
        torch=torch.__version__, torch_npu=torch_npu.__version__, extension=dg._C.__file__,
        extension_sha256=hashlib.sha256(Path(dg._C.__file__).read_bytes()).hexdigest(),
        communication_library_sha256={Path(path).name: hashlib.sha256(Path(path).read_bytes()).hexdigest()
                                      for path in loaded_communication_libraries},
        loaded_communication_libraries=loaded_communication_libraries,
        headers=headers, world_size=64, num_tokens=1024, hidden=5120, topk=6,
        intermediate_hidden=2304, experts=384, shared_experts=1, routing="balanced",
        dispatch_urma_write=False, combine_urma=True, low_latency=True, union_sync=None,
        profiler_enabled=False, diagnostic_only=True, timer_in_performance=False, timer_diagnostic_samples=0, padding_dtype="bfloat16", padding_shape=[20000,30000],
        padding_calls=20, submitted_calls=30, discarded_calls=5, retained_calls=25,
        clock_alignment_scope="calibration and stream release before the allreduce/padding window; no per-call waits",
        end_to_end_latency=None, clock_warmup="independent sleep_until(0) before three unchanged standard ClockAlign validations; outside performance",
    )
    (directory / "metadata.json").write_text(json.dumps(metadata, indent=2))
    stage("continuous_without_profiler")
    experimental = torch_npu.profiler._ExperimentalConfig(
        profiler_level=torch_npu.profiler.ProfilerLevel.Level0,
        export_type=[torch_npu.profiler.ExportType.Text],
    )
    with clock.launch("continuous submission window") as (alignment, release):
        # All clock calibration host/device synchronization happens here.
        release()
        with nullcontext():
            dist.all_reduce(allreduce, group=group)
            torch.npu.synchronize()
            # Required uninterrupted submission window starts here.
            for _ in range(20):
                torch.exp(padding, out=padding_out)
            for _ in range(30):
                case.run_fused(use_rms_norm=False, low_latency=True)
            # Export/synchronization is permitted only after the last submission.
    (directory / "clock_alignment.json").write_text(json.dumps(alignment, indent=2))
    torch.npu.synchronize()
    last = measure('mte_dispatch_urma_combine_continuous_final_vs_native_reference', case.y, reference)
    agree('continuous_final_numerical', last['pass_check'])
    (directory / "continuous_completion.json").write_text(json.dumps(dict(status="PASS", submitted_calls=30, profiler_enabled=False, post_window_correctness="PASS")))
    stage("continuous_without_profiler_pass")
    dist.barrier(group)
    dist.destroy_process_group()


if __name__ == "__main__":
    main()
