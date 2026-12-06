"""Public API latency baseline; no claims about isolated kernel duration."""
import argparse
import ast
import hashlib
import json
import math
import os
from pathlib import Path
import random
import time


def percentile(values, fraction):
    ordered = sorted(values)
    x = (len(ordered) - 1) * fraction
    lower = int(x)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (x - lower)


def stats(values):
    assert values and all(math.isfinite(x) and x > 0 for x in values)
    return {'count': len(values), 'mean_us': sum(values) / len(values),
            'p50_us': percentile(values, .5), 'p90_us': percentile(values, .9),
            'p99_us': percentile(values, .99), 'max_us': max(values)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bench-output-dir', required=True)
    parser.add_argument('--source', required=True)
    parser.add_argument('--batch', type=int, required=True)
    parser.add_argument('--samples', type=int, default=100)
    parser.add_argument('--blocks', type=int, default=3)
    args = parser.parse_args()
    assert args.batch in (32, 64, 128) and args.samples >= 100 and args.blocks == 3
    import torch
    import torch_npu  # noqa: F401
    import deep_ep
    from deep_ep import ElasticBuffer
    from deep_ep._store import StoreGroup

    run, source = Path(args.bench_output_dir), Path(args.source)
    rank, world = int(os.environ['RANK']), int(os.environ['WORLD_SIZE'])
    assert world == 16
    torch.npu.set_device(int(os.environ['LOCAL_RANK']))
    assert Path(deep_ep.__file__).resolve().parent == Path(os.environ['DEEPEP_TEST_PACKAGE_ROOT']).resolve()
    os.environ['DEEPEP_LL_BACKEND'] = 'rdma'
    os.environ['DEEPEP_UBX_EP16_COMBINE_META'] = '1'
    group = StoreGroup.from_env(namespace='ep16-combine-api-perf', timeout=180)
    buffer = ElasticBuffer(group=group, num_bytes=8 << 30, num_max_tokens_per_rank=128,
                           hidden=0, num_topk=0, explicitly_destroy=True, use_1g_huge_pages=False)
    # Execute only the pinned ST's two pure routing functions; no script main.
    route_file = source / 'tests/elastic/test_ep_low_latency.py'
    text = route_file.read_text()
    nodes = [n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name in ('make_random_expert_indices', 'make_routes')]
    assert len(nodes) == 2
    namespace = {'random': random, 'math': math, 'BALANCED_ROUTE_SEED': 20261014}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(route_file), 'exec'), namespace)
    bs, h = args.batch, 3584
    routes = namespace['make_routes'](world, bs, 8, 384, 0, 'normal')
    route_hash = hashlib.sha256(json.dumps(routes, separators=(',', ':')).encode()).hexdigest()
    assert len(set(group.all_gather(route_hash, 'route identity'))) == 1
    lanes = torch.arange(h, dtype=torch.int32) % 8
    original = [((lanes[None, :] + torch.arange(bs)[:, None] + s) % 16 - 8).float() / 8 for s in range(world)]
    weights_host = torch.tensor([1, -2, 0, 4, -1, 2, -4, 1], dtype=torch.float32).repeat(bs, 1) / 8
    weights = weights_host.npu()
    x = (original[rank].to(torch.float8_e4m3fn).npu(), torch.ones((bs, 28)).npu())
    indices = torch.tensor(routes[rank], dtype=torch.int64).npu()
    rows = [(e, s, t) for e in range(rank * 24, (rank + 1) * 24)
            for s in range(world) for t in range(bs) for route in routes[s][t] if route == e]
    expected_hidden = torch.stack([original[s][t] for _, s, t in rows])
    expert_host = torch.stack([(original[s][t] + (e % 7 - 3) / 8).to(torch.bfloat16) for e, s, t in rows])
    expert_out = expert_host.npu().contiguous()
    golden = torch.zeros((bs, h), dtype=torch.float32)
    for t in range(bs):
        for k, expert in enumerate(routes[rank][t]):
            golden[t] += (original[rank][t] + (expert % 7 - 3) / 8).to(torch.bfloat16).float() * weights_host[t, k]
    golden = golden.to(torch.bfloat16)
    input_hash = hashlib.sha256(original[rank].numpy().tobytes() + weights_host.numpy().tobytes()).hexdigest()

    def dispatch():
        return buffer.dispatch(x, topk_idx=indices, topk_weights=weights, num_experts=384,
                               num_max_tokens_per_rank=128, do_expand=True, do_cpu_sync=True)

    records = []
    with torch.no_grad():
        recv, _, _, handle, _ = dispatch()
        actual_hidden = recv[0].float() * recv[1].float().repeat_interleave(128, dim=1)
        assert torch.equal(actual_hidden.cpu(), expected_hidden)
        assert handle.num_expanded_tokens == len(rows)
        for mode in ('v0', 'v1'):
            os.environ['DEEPEP_UBX_EP16_COMBINE_MODE'] = mode
            result = buffer.combine(expert_out, handle)[0]
            assert torch.equal(result.cpu(), golden)
        for phase in ('combine', 'dispatch_combine'):
            for block in range(args.blocks):
                order = ('v0', 'v1') if block % 2 == 0 else ('v1', 'v0')
                for mode in order:
                    os.environ['DEEPEP_UBX_EP16_COMBINE_MODE'] = mode
                    def operation():
                        nonlocal handle
                        if phase == 'dispatch_combine':
                            _, _, _, handle, _ = dispatch()
                        return buffer.combine(expert_out, handle)[0]
                    for _ in range(10):
                        last = operation()
                    torch.npu.synchronize()
                    assert torch.equal(last.cpu(), golden)
                    starts = [torch.npu.Event(enable_timing=True) for _ in range(args.samples)]
                    ends = [torch.npu.Event(enable_timing=True) for _ in range(args.samples)]
                    for i in range(args.samples):
                        group.barrier('sample start:' + phase + ':' + str(block) + ':' + mode + ':' + str(i))
                        starts[i].record()
                        before = time.perf_counter_ns()
                        last = operation()
                        ends[i].record()
                        torch.npu.synchronize()
                        wall_us = (time.perf_counter_ns() - before) / 1000
                        event_us = starts[i].elapsed_time(ends[i]) * 1000
                        records.append({'phase': phase, 'block': block, 'mode': mode,
                                        'sample': i, 'wall_us': wall_us, 'device_event_us': event_us})
                    assert torch.equal(last.cpu(), golden)
        torch.npu.synchronize()
    (run / ('rank-' + str(rank) + '.json')).write_text(json.dumps({
        'rank': rank, 'route_sha256': route_hash, 'input_sha256': input_hash,
        'routing_source_sha256': hashlib.sha256(text.encode()).hexdigest(),
        'correctness': 'PASS', 'records': records}, allow_nan=False))
    group.barrier('all samples saved')
    if rank == 0:
        peers = [json.loads((run / ('rank-' + str(r) + '.json')).read_text()) for r in range(world)]
        assert all(p['correctness'] == 'PASS' and p['route_sha256'] == route_hash for p in peers)
        assert [p['rank'] for p in peers] == list(range(world))
        measurements = []
        for phase in ('combine', 'dispatch_combine'):
            for mode in ('v0', 'v1'):
                filtered = [[v for v in p['records'] if v['phase'] == phase and v['mode'] == mode] for p in peers]
                assert all(len(items) == args.blocks * args.samples for items in filtered)
                keys = [(v['block'], v['sample']) for v in filtered[0]]
                assert all([(v['block'], v['sample']) for v in items] == keys for items in filtered)
                entry = {'phase': phase, 'mode': mode, 'unit': 'us'}
                for metric in ('wall_us', 'device_event_us'):
                    maxima = [max(items[i][metric] for items in filtered) for i in range(len(keys))]
                    rank_means = [sum(v[metric] for v in items) / len(items) for items in filtered]
                    entry[metric] = {'per_round_rank_max': stats(maxima),
                                     'rank_mean_us': rank_means,
                                     'slowest_rank': max(range(world), key=lambda r: rank_means[r]),
                                     'block_mean_us': [sum(value for (block, _), value in zip(keys, maxima) if block == b) / args.samples for b in range(args.blocks)]}
                measurements.append(entry)
        pair_histogram = [0] * 9
        for source_rank, tokens in enumerate(routes):
            for selected in tokens:
                m = sum((expert // 24 == (source_rank ^ 2)) or (((source_rank ^ (expert // 24)) & 2) != 0 and source_rank // 4 != (expert // 24) // 4) for expert in selected)
                pair_histogram[m] += 1
        predicted = {'v0': sum(m * count * 7680 for m, count in enumerate(pair_histogram)),
                     'v1': sum((15360 if m >= 3 else m * 7680) * count for m, count in enumerate(pair_histogram))}
        summary = {'status': 'API_PERF_PASS', 'batch': bs, 'seed': 0, 'route': 'normal',
                   'route_sha256': route_hash, 'samples_per_mode_phase': args.blocks * args.samples,
                   'timing_scope': 'Public API completed latency; includes Python, allocation, Host sync, rank completion; excludes GEMM; event values are API envelopes, not isolated kernels',
                   'per_sample_host_barrier_outside_timing': True, 'clock_alignment': 'host barrier only',
                   'measurements': measurements, 'correctness_ranks': world,
                   'pair_m_histogram': pair_histogram, 'predicted_pair_to_source_bytes': predicted,
                   'byte_counts_are': 'routing prediction, not measured transport counters'}
        (run / 'summary.json').write_text(json.dumps(summary, indent=2, allow_nan=False))
    group.barrier('summary saved')
    buffer.destroy()
    del buffer
    group.close()


if __name__ == '__main__':
    main()
