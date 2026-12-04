"""Identical EP64 harness for original vs prefix-extracted JIT header."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import sys

import torch
import torch.distributed as dist
import torch.multiprocessing as mp

# Both arms import this same, separately verified original test fixture.
sys.path.insert(0, '/deepep-test/timer-src/main-timer/tests')
from test_mega_moe import MegaMoECase
import deep_gemm
from deep_gemm.mega import timer as protocol
from deep_gemm.testing.envs import init_dist


def fingerprint(tensors):
    digest = hashlib.sha256()
    for name, tensor in tensors:
        digest.update(name.encode())
        digest.update(str((tuple(tensor.shape), tensor.dtype)).encode())
        digest.update(tensor.detach().contiguous().view(torch.uint8).cpu().numpy().tobytes())
    return digest.hexdigest()


def metadata_sample(timer):
    count = protocol.COUNTERS_PER_CORE
    index = protocol.FIXED_NAMES.index('AIV_METADATA')
    # Copy only compact metadata counters for repeated measurements, not 204MiB.
    pairs = timer.as_strided((32, 2), (3 * count, 1), storage_offset=count + index * 2)
    pairs = pairs.contiguous().cpu().tolist()
    versions = timer.as_strided((96,), (count,), storage_offset=protocol.VERSION_OFFSET)
    assert all(v == protocol.TIMER_PROTOCOL_VERSION for v in versions.contiguous().cpu().tolist())
    counters = timer.narrow(0, protocol.N_TIMING_COUNTER, 96 * protocol.DYNAMIC_ITER_PER_CORE)
    counters = counters.view(96, protocol.DYNAMIC_ITER_PER_CORE)[:, :len(protocol.DYNAMIC_NAMES)]
    assert all(0 <= n <= protocol.MAX_DYNAMIC_ITER for row in counters.contiguous().cpu().tolist() for n in row)
    assert all(0 < begin <= end for begin, end in pairs)
    return [(end - begin) / 1000 for begin, end in pairs]


def worker(local, args):
    rank, world, group = init_dist(local, 8)
    assert world == 64
    output = args.output_dir
    output.mkdir(parents=True, exist_ok=True)
    result_path = output / f'rank{rank:04d}_summary.json'
    assert not result_path.exists()
    case = MegaMoECase(group, 5120, 2304, 384, 6, 1024,
                      num_shared_experts=1, activation_clamp=10,
                      with_baseline=False, routing='balanced')
    case.create_inputs(1024)
    timer = protocol.allocate_timer(case.y.device)
    inputs = [('x', case.buffer.x[:1024]), ('sf', case.buffer.x_sf[:1024]),
              ('routes', case.buffer.topk_idx[:1024]), ('weights', case.buffer.topk_weights[:1024])]
    for label, pair in [('l1', case.transformed_l1_weights), ('l2', case.transformed_l2_weights),
                        ('shared_l1', case.transformed_shared_l1_weights),
                        ('shared_l2', case.transformed_shared_l2_weights)]:
        inputs.extend((label + str(i), tensor) for i, tensor in enumerate(pair))
    input_hash = fingerprint(inputs)

    if local == 0:
        deep_gemm._C.set_dry_run(True)
        try:
            case.run_fused(low_latency=True)
            case.run_fused(low_latency=True, timer=timer)
        finally:
            deep_gemm._C.set_dry_run(False)
    dist.barrier(group)
    for _ in range(5):
        case.run_fused(low_latency=True)
    torch.npu.synchronize()
    flat = case.buffer.topk_idx[:1024].reshape(-1)
    expected = torch.zeros(384, dtype=torch.int32, device=case.y.device)
    expected.scatter_add_(0, flat, torch.ones_like(flat, dtype=torch.int32))
    dist.all_reduce(expected, group=group)
    assert torch.equal(case.buffer.expert_recv_count.sum(dim=0), expected.reshape(world, -1)[rank])
    assert torch.isfinite(case.y).all().item()
    output_hash = fingerprint([('y', case.y)])

    inclusive = []
    for _ in range(20):
        dist.barrier(group)
        torch.npu.synchronize()
        start, end = torch.npu.Event(enable_timing=True), torch.npu.Event(enable_timing=True)
        start.record()
        case.run_fused(low_latency=True)
        end.record()
        end.synchronize()
        elapsed = torch.tensor([start.elapsed_time(end) * 1000], device=case.y.device)
        dist.all_reduce(elapsed, op=dist.ReduceOp.MAX, group=group)
        inclusive.append(elapsed.item())

    for _ in range(5):
        timer.zero_()
        case.run_fused(low_latency=True, timer=timer)
        torch.npu.synchronize()
    dist.barrier(group)
    samples = []
    for _ in range(10):
        timer.zero_()
        dist.barrier(group)
        torch.npu.synchronize()
        case.run_fused(low_latency=True, timer=timer)
        torch.npu.synchronize()
        samples.append(metadata_sample(timer))
    protocol.export_trace(timer.cpu().numpy(), output / 'trace', rank=rank)
    result = dict(rank=rank, world=world, arm=args.arm, block=args.block,
                  input_sha256=input_hash, output_sha256=output_hash, expert_counts_valid=True,
                  inclusive_slowest_rank_us=inclusive, metadata_us=samples,
                  config=dict(bs=1024, topk=6, experts=384, hidden=5120,
                              intermediate_hidden=2304, shared=1, routing='balanced', low_latency=True),
                  warmup=5, timer_warmup=5, timing_iterations=20, metadata_iterations=10)
    result_path.write_text(json.dumps(result, indent=2))
    if rank == 0:
        print(json.dumps(dict(arm=args.arm, block=args.block,
                             inclusive_median_us=statistics.median(inclusive))), flush=True)
    torch.npu.synchronize()
    case.destroy()
    dist.barrier(group)
    dist.destroy_process_group()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--arm', choices=('A', 'B'), required=True)
    parser.add_argument('--block', type=int, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    options = parser.parse_args()
    mp.spawn(worker, args=(options,), nprocs=8)
