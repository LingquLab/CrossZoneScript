"""One persistent token-major push-only kernel; only metadata rows alternate."""
import argparse
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import sys

from abba_pushonly_common import PIN, PRODUCT_HEAD, schedule, validate_records


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def worker(local_rank, args):
    sys.path[:0] = [str(args.snapshot), str(args.snapshot / 'tests')]
    import torch
    import torch.distributed as dist
    import deep_gemm
    from megamoe_tilexr_dispatch import DispatchDomain
    from megamoe_tilexr_trace import export_trace
    from test_mega_moe import balanced_route_ids, make_npu_fp4, make_npu_fp8

    assert Path(deep_gemm._C.__file__).resolve().parent == args.snapshot / 'deep_gemm'
    manifest = json.loads((args.snapshot / 'ep32-build-source.json').read_text())
    assert manifest['original_revision'] == PIN and manifest['push_only_diagnostic']
    assert all(digest(args.snapshot / name) == value for name, value in manifest['kernel_sha256'].items())
    assert digest(Path(deep_gemm._C.__file__)) == manifest['reused_extension_sha256']
    rank = int(os.environ['RANK']) * 8 + local_rank
    world, tokens, hidden, intermediate, experts, topk, shared = 16, 256, 5120, 2304, 384, 6, 1
    local_experts = experts // world
    torch.set_num_threads(1)
    torch.npu.set_device(local_rank)
    os.environ['TILEXR_COMM_ID'] = f'{args.master}:{args.port}'
    dist.init_process_group('gloo', init_method=f'tcp://{args.master}:{args.port}',
                            rank=rank, world_size=world, timeout=timedelta(seconds=180))
    try:
        weights = deep_gemm.transform_weights_for_mega_moe(
            make_npu_fp4((local_experts, 2 * intermediate, hidden), 20000 + rank),
            make_npu_fp4((local_experts, hidden, intermediate), 21000 + rank))
        shared_weights = deep_gemm.transform_weights_for_mega_moe(
            make_npu_fp8((2 * intermediate, hidden), 24000),
            make_npu_fp8((hidden, intermediate), 25000))
        routes = [balanced_route_ids(tokens, topk, experts, world, source) for source in range(world)]
        buckets = [[] for _ in range(local_experts)]
        for source, table in enumerate(routes):
            for token, row in enumerate(table):
                for slot, expert in enumerate(row):
                    if expert // local_experts == rank:
                        buckets[expert % local_experts].append((source, token, slot))
        assert all(len(rows) == 64 for rows in buckets)
        with DispatchDomain(dist.group.WORLD, args.work / 'install', args.work / 'TileXR/include',
                            (experts, tokens, topk, hidden, intermediate, shared),
                            args.domain, False, clock_align=True, combine_sentinel=True) as domain:
            state = deep_gemm._C._tilexr_stage_views(domain.handle, experts, tokens, topk, hidden, intermediate, shared)
            assert bool(state.get('combine_token_major', False)) and state['ring_blocks'] >= local_experts
            inputs, buffer = domain.slice_inputs(domain.handle), domain.buffer
            metadata_offset = (inputs[7].data_ptr() - buffer.data_ptr() + inputs[7].nbytes + 511) // 512 * 512
            dst_metadata = buffer[metadata_offset:metadata_offset + tokens * topk * 4].view(torch.int32)
            offset = state['combine_input'].data_ptr() - buffer.data_ptr()
            banks = buffer[offset:offset + 2 * 7 * tokens * hidden * 2].view(torch.bfloat16).reshape(2, 7, tokens, hidden)
            assert (banks.view(torch.int16) == 0x7fc0).all().item()
            local_routes = torch.tensor(routes[rank], dtype=torch.int64)
            dst_metadata.copy_(((local_routes // local_experts) << 24 | (local_routes % local_experts)).reshape(-1).to(torch.int32))
            inputs[2].copy_(local_routes)
            inputs[3].fill_(1)
            indices = torch.arange(hidden, dtype=torch.int32)
            metadata = {mode: torch.full_like(state['source_metadata'], -1) for mode in 'AB'}
            prefixes = torch.zeros_like(state['prefixes'])
            state['routed_output'].fill_(float('nan'))
            for expert, rows in enumerate(buckets):
                source, token, slot = torch.tensor(rows, dtype=torch.int32).unbind(1)
                values = ((source[:, None] * 3 + token[:, None] * 5 + slot[:, None] * 7
                           + rank * 13 + indices) % 31 - 15).to(torch.bfloat16)
                start = expert * 256
                state['routed_output'][start:start + len(rows)].copy_(values)
                for mode, row in [('A', slot * tokens + token), ('B', token * topk + slot)]:
                    metadata[mode][start:start + len(rows)].copy_((source << 24) | row)
                prefixes[expert, :world].copy_(torch.bincount(source.to(torch.int64), minlength=world).cumsum(0).to(torch.int32))
            cpu_metadata = {mode: value.cpu() for mode, value in metadata.items()}
            valid = cpu_metadata['A'] != -1
            assert int(valid.sum()) == 1536
            assert torch.equal(valid, cpu_metadata['B'] != -1)
            assert torch.equal(cpu_metadata['A'][valid] >> 24, cpu_metadata['B'][valid] >> 24)
            assert all(value[valid].unique().numel() == 1536 and
                       int((value[valid] & 0xffffff).max()) < 1536 for value in cpu_metadata.values())
            shared_values = ((rank * 2 + torch.arange(tokens)[:, None] + indices) % 17 - 8).to(torch.bfloat16)
            expected = torch.stack([((rank * 3 + torch.arange(tokens)[:, None] * 5 + slot * 7
                + (local_routes[:, slot, None] // local_experts) * 13 + indices) % 31 - 15).to(torch.bfloat16)
                for slot in range(topk)])
            output = torch.full((tokens, hidden), float('nan'), dtype=torch.bfloat16, device='npu')
            stats = torch.zeros(local_experts, dtype=torch.int32, device='npu')
            phase = (torch.zeros(deep_gemm._C.get_dispatch_phase_trace_shape(1024), dtype=torch.int64, device='npu')
                     if args.phase == 'profile' else None)
            start_event, end_event = torch.npu.Event(enable_timing=True), torch.npu.Event(enable_timing=True)

            def pointers():
                return {name: value.data_ptr() for name, value in dict(buffer=buffer, source=state['routed_output'],
                    source_metadata=state['source_metadata'], dst_metadata=dst_metadata,
                    output=output, stats=stats, weights0=weights[0][0], shared0=shared_weights[0][0]).items()}

            def tensor_sha(value):
                return hashlib.sha256(value.detach().cpu().contiguous().view(torch.uint8).numpy().tobytes()).hexdigest()

            tag = 'mega_moe_dispatch_urma_trace.' if phase is not None else 'mega_moe_dispatch_urma.'
            cache = Path(os.environ['DG_JIT_CACHE_DIR']) / 'cache'
            def binary_snapshot():
                entries = sorted(path for path in cache.glob(tag + '*') if (path / '.committed').is_file())
                assert len(entries) == 1, 'MULTIPLE_ABBA_KERNELS'
                binary = entries[0] / 'kernel.o'
                return dict(entry=entries[0].name, sha256=digest(binary), bytes=binary.stat().st_size,
                            source_sha256=digest(entries[0] / 'kernel.asc'))
            def binary_signature():
                return [(path.parent.name, path.stat().st_size, path.stat().st_mtime_ns)
                        for path in sorted(cache.glob(tag + '*/kernel.o'))]

            identity = dict(rank=rank, pid=os.getpid(), native_revision=PIN, product_head=PRODUCT_HEAD,
                pointers_before=pointers(), payload_sha256_before=tensor_sha(state['routed_output']),
                metadata_sha256={mode: tensor_sha(value) for mode, value in metadata.items()},
                metadata_rank_bits_equal=True, metadata_valid_rows=1536,
                native_hint_token_major=True, kernel_hashes_verified=True,
                extension_sha256=manifest['reused_extension_sha256'])
            records, signature = [], None
            for spec in schedule(args.phase):
                iteration, mode, bank = spec['round'], spec['mode'], spec['bank']
                assert pointers() == identity['pointers_before'], 'WORKSPACE_CHANGED'
                state['source_metadata'].copy_(metadata[mode])
                state['prefixes'].copy_(prefixes)
                state['count'].fill_(local_experts * (1 << 24) + local_experts)
                state['progress'][0, 1:1+local_experts, :, 0].fill_(8)
                state['progress'][2, 0, 0, 0] = hidden // 256
                banks[bank, :topk].fill_(float('nan'))
                banks[bank, topk].copy_(shared_values)
                buffer[:8].view(torch.int64).fill_(iteration + 1)
                output.fill_(float('nan'))
                stats.zero_()
                if phase is not None:
                    phase.zero_()
                torch.npu.synchronize()
                dist.barrier()
                with domain.clock.launch('combine') as (alignment, before):
                    def ready():
                        before()
                        start_event.record()
                    deep_gemm._C.fp8_fp4_mega_moe(output, *weights, *shared_weights, stats, domain.handle,
                        domain.handle.buffer_ptrs, rank, tokens, experts, topk, hidden, intermediate, shared,
                        (1, 1, 32), 'swiglu', 10.0, True, None, None, True, None, False,
                        0, ready, False, phase, 'combine')
                    end_event.record()
                    torch.npu.synchronize()
                row = dict(spec, rank=rank, pid=os.getpid(), world_size=world, tokens=tokens,
                    abba=True, push_only=True, sentinel=True, urma=False,
                    duration_us=float(start_event.elapsed_time(end_event)) * 1000, alignment=alignment,
                    profiled=args.phase == 'profile' and spec['measured'], payload_checked=False,
                    output_checked=False, tail_restore_checked=False, workspace_stable=True, binary_stable=True)
                if iteration == 0:
                    identity['binary_before'] = binary_snapshot()
                    signature = binary_signature()
                assert signature == binary_signature(), 'JIT_BINARY_CHANGED'
                row['jit_entry'] = identity['binary_before']['entry']
                if spec['block'] == 0 or row['profiled']:
                    dist.barrier()
                    received = banks[bank, :topk]
                    if mode == 'B':
                        received = received.view(tokens, topk, hidden).transpose(0, 1)
                    received = received.cpu().contiguous()
                    mismatch = int((received.view(torch.int16) != expected.view(torch.int16)).sum())
                    nan = int(received.isnan().sum())
                    untouched = bool(output.isnan().all().item())
                    bad = torch.tensor([int(bool(mismatch or nan or not untouched))], dtype=torch.int64)
                    dist.all_reduce(bad)
                    row.update(payload_checked=True, mismatch=mismatch, nan=nan, reduced_output_untouched=untouched)
                    assert not int(bad.item()), 'ABBA_PAYLOAD_CHECK_FAILED'
                if row['profiled']:
                    filename = f'rank{rank:02d}-abba{spec["position"]}-{mode}-bank{bank}-phase.npy'
                    info = export_trace(phase, args.output / filename, 'combine', clock_alignment=alignment)
                    assert info['complete'] and info['records'] > 0 and info['dropped'] == 0
                    row['trace_file'] = filename
                records.append(row)
            identity.update(pointers_after=pointers(), payload_sha256_after=tensor_sha(state['routed_output']),
                            binary_after=binary_snapshot())
            validate_records(records, identity, args.phase)
            (args.output / f'rank{rank:02d}.json').write_text(json.dumps(records) + '\n')
            (args.output / f'rank{rank:02d}-abba-identity.json').write_text(json.dumps(identity, indent=2) + '\n')
            state = inputs = buffer = banks = dst_metadata = None
    finally:
        dist.destroy_process_group()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    for name in ('snapshot', 'work', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--master', required=True)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--domain', type=int, required=True)
    parser.add_argument('--phase', choices=('perf', 'profile'), required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    import torch
    torch.multiprocessing.spawn(worker, args=(args,), nprocs=8)
