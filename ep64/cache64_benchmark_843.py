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
    assert Path(dg.get_library_root_path()).resolve() == (SOURCE / "deep_gemm").resolve()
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

    def snapshot_packets():
        # Diagnostic snapshots freeze all ranks AFTER kernel completion only.
        layout = {'size': 4628414464, 'route_offset': 92453888, 'route_count': 2359296, 'slots_per_expert': 6144, 'source_rows_offset': 472402944, 'source_prefix_offset': 472404480, 'inbox_prefix_offset': 472406016, 'inbox_offset': 2550162432, 'send_offset': 472409088, 'packets_per_source': 384, 'packet_bytes': 84544, 'commit_offset': 84512, 'retired_offset': 128}
        raw = case.buffer.buffer.view(torch.uint8)
        assert raw.numel() == layout['size']
        def integers(offset, count, dtype):
            width = torch.empty((), dtype=dtype).element_size()
            return raw[offset:offset + count * width].view(dtype).cpu().tolist()
        epoch = integers(layout['retired_offset'], 1, torch.int64)[0]
        source_counts = integers(layout['source_rows_offset'], 384, torch.int32)
        source_prefixes = integers(layout['source_prefix_offset'], 384, torch.int32)
        inbox_prefixes = integers(layout['inbox_prefix_offset'], 768, torch.int32)
        routes = integers(layout['route_offset'], layout['route_count'], torch.int32)
        x = case.buffer.x.view(torch.uint8).cpu().numpy().tobytes()
        sf = case.buffer.x_sf.view(torch.uint8).cpu().numpy().tobytes()
        def digest(blob): return hashlib.sha256(blob).hexdigest()
        expected, received, routed_expected = [], [], []
        by_x, by_sf, expected_pairs = {}, {}, set()
        for expert, count in enumerate(source_counts):
            peer = expert // 6
            for slot in range(count):
                token = routes[expert * layout['slots_per_expert'] + slot] // 6
                assert 0 <= token < 1024
                routed_expected.append([peer,digest(x[token*5120:(token+1)*5120] + sf[token*160:(token+1)*160])])
            if peer // 8 == rank // 8:
                continue
            for first in range(0, count, 16):
                n = min(16, count-first)
                tokens = [routes[expert * layout['slots_per_expert'] + first + row] // 6 for row in range(n)]
                assert all(0 <= token < 1024 for token in tokens)
                expected.append(dict(source=rank,destination=peer,expert=expert,chunk=first//16,
                    rows=n,epoch=epoch,prefix=source_prefixes[expert],
                    x_sha=digest(b''.join(x[token*5120:(token+1)*5120] for token in tokens)),
                    sf_sha=digest(b''.join(sf[token*160:(token+1)*160] for token in tokens))))
        for source in range(64):
            if source // 8 == rank // 8:
                continue
            for local_expert in range(6):
                # The balanced shape gives exactly16rows/source/expert and one packet.
                prefix = inbox_prefixes[(epoch & 1)*384 + source*6 + local_expert]
                packet = source * layout['packets_per_source'] + prefix
                begin = layout['inbox_offset'] + packet * layout['packet_bytes']
                blob = raw[begin:begin+layout['packet_bytes']].cpu().numpy().tobytes()
                descriptor = int.from_bytes(blob[:8],'little')
                n = (descriptor >> 16) & 0xffff
                received.append(dict(source=source,destination=rank,expert=descriptor & 0xffff,
                    chunk=descriptor >> 32,rows=n,epoch=int.from_bytes(blob[layout['commit_offset']:layout['commit_offset']+8],'little'),
                    prefix=prefix,expected_expert=rank*6+local_expert,
                    x_sha=digest(blob[32:32+n*5120]),sf_sha=digest(blob[32+n*5120:32+n*(5120+160)])))
                for slot in range(min(n,16)):
                    xb=blob[32+slot*5120:32+(slot+1)*5120]
                    sb=blob[32+n*5120+slot*160:32+n*5120+(slot+1)*160]
                    entry=dict(source=source,expert=descriptor & 0xffff,slot=slot,x=xb,sf=sb)
                    by_x[digest(xb)]=entry;by_sf[digest(sb)]=entry
                    expected_pairs.add(digest(xb+sb))
        # This balanced shape has6144routed rows, below the12288-row ring capacity.
        # Compare row multisets so the legal row permutation does not affect the check.
        routed_x = case.buffer.l1_acts[:6144].view(torch.uint8).cpu().numpy().tobytes()
        routed_sf = case.buffer.l1_acts_sf[:6144].view(torch.uint8).cpu().numpy().tobytes()
        routed_received = [digest(routed_x[row*5120:(row+1)*5120] + routed_sf[row*160:(row+1)*160]) for row in range(6144)]
        component_errors=[]
        for row,paired_digest in enumerate(routed_received):
            if paired_digest in expected_pairs:continue
            xb=routed_x[row*5120:(row+1)*5120];sb=routed_sf[row*160:(row+1)*160]
            match=by_x.get(digest(xb)) or by_sf.get(digest(sb))
            if match is None:continue  # Seven local peers are not in cross-host packets.
            xd=[i for i,(a,b) in enumerate(zip(xb,match['x'])) if a!=b]
            sd=[i for i,(a,b) in enumerate(zip(sb,match['sf'])) if a!=b]
            if xd or sd:
                component_errors.append(dict(row=row,core=row%32,source=match['source'],expert=match['expert'],slot=match['slot'],
                    x_bad_bytes=len(xd),sf_bad_bytes=len(sd),
                    x_poison_bytes=sum(xb[i] == 0xA5 for i in xd), sf_poison_bytes=sum(sb[i] == 0xA5 for i in sd),
                    x_zero_bytes=sum(xb[i] == 0 for i in xd), sf_zero_bytes=sum(sb[i] == 0 for i in sd),
                    x_examples=[[i,xb[i],match['x'][i]] for i in xd[:8]],
                    sf_examples=[[i,sb[i],match['sf'][i]] for i in sd[:8]]))
        (directory/'packet_snapshot.json').write_text(json.dumps(dict(rank=rank,epoch=epoch,
            expected=expected,received=received,routed_expected=routed_expected,
            routed_received=routed_received,component_errors=component_errors,after_kernel_completion=True),indent=2))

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
                         num_shared_experts=1, dispatch_urma_write=True)
    base.prepare_combine_urma([r // 8 for r in range(64)])
    case.buffer = dg.SymmBuffer(group, 384, 1024, 6, 5120, 2304,
                                num_shared_experts=1, base=base)
    assert case.buffer.dispatch_urma_write and case.buffer._union_port_ids is None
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
    # Diagnostic only: poison inbox payload before the first real URMA call.
    # Leave descriptor and commit zero so this does not manufacture readiness.
    raw_inbox_workspace = case.buffer.buffer.view(torch.uint8)
    assert raw_inbox_workspace.numel() == 4628414464
    inbox_packet_count = 64 * 384
    inbox_packets = raw_inbox_workspace[2550162432:2550162432 + inbox_packet_count * 84544].view(inbox_packet_count, 84544)
    inbox_packets.fill_(0xA5)
    inbox_packets[:, :32].zero_()
    inbox_packets[:, 84512:84544].zero_()
    torch.npu.synchronize()
    assert inbox_packets[0, 32].item() == inbox_packets[-1, 84511].item() == 0xA5
    assert not inbox_packets[:, 84512:84544].count_nonzero().item()
    (directory / "inbox_prefill.json").write_text(json.dumps(dict(
        payload_byte=0xA5, descriptor_byte=0, commit_byte=0,
        packet_count=inbox_packet_count, packet_bytes=84544,
        kernel_revision="f6c6b4b13b82c8e465e951c76b81d6872e4a3825", host_extension_revision="8437522b3f29e1883c97861ee0c14990bb8da20a",
        before_first_urma_call=True, outside_continuous_window=True)))
    dist.barrier(group)
    stage("warmup_urma")
    first_urma = None
    for repeat in range(3):
        case.run_fused(use_rms_norm=False, low_latency=True)
        torch.npu.synchronize()
        if repeat == 0:
            dist.barrier(group)
            try:
                snapshot_packets()
            except Exception as exc:
                (directory/'packet_snapshot_error.json').write_text(json.dumps(dict(error_type=type(exc).__name__,message=str(exc))))
            dist.barrier(group)
        metrics = measure(f'urma_repeat_{repeat}_vs_native_reference', case.y, reference)
        metrics['worst_token_routes'] = case.topk_idx[metrics['worst_token']].cpu().tolist()
        if first_urma is None:
            first_urma = case.y.clone()
        else:
            measure(f'urma_repeat_{repeat}_vs_first_urma', case.y, first_urma)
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
        revision="f6c6b4b13b82c8e465e951c76b81d6872e4a3825", rank=rank,
        host_extension_revision="8437522b3f29e1883c97861ee0c14990bb8da20a", device_header_revision="f6c6b4b13b82c8e465e951c76b81d6872e4a3825",
        fresh_jit_cache=True, experimental_prefix_cache_allocating=True,
        torch=torch.__version__, torch_npu=torch_npu.__version__, extension=dg._C.__file__,
        extension_sha256=hashlib.sha256(Path(dg._C.__file__).read_bytes()).hexdigest(),
        communication_library_sha256={Path(path).name: hashlib.sha256(Path(path).read_bytes()).hexdigest()
                                      for path in loaded_communication_libraries},
        loaded_communication_libraries=loaded_communication_libraries,
        headers=headers, world_size=64, num_tokens=1024, hidden=5120, topk=6,
        intermediate_hidden=2304, experts=384, shared_experts=1, routing="balanced",
        dispatch_urma_write=True, combine_urma=True, low_latency=True, union_sync=None,
        profiler_enabled=False, diagnostic_only=True, inbox_payload_prefill=0xA5, timer_in_performance=False, timer_diagnostic_samples=0, padding_dtype="bfloat16", padding_shape=[20000,30000],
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
    last = measure('continuous_final_vs_native_reference', case.y, reference)
    agree('continuous_final_numerical', last['pass_check'])
    (directory / "continuous_completion.json").write_text(json.dumps(dict(status="PASS", submitted_calls=30, profiler_enabled=False, post_window_correctness="PASS")))
    stage("continuous_without_profiler_pass")
    dist.barrier(group)
    dist.destroy_process_group()


if __name__ == "__main__":
    main()
