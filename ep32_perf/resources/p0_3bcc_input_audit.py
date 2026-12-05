"""Test-only native-byte admission and raw-first export for fixed3bcc counts v4; no package edits.
在首次正确性和每次画像native调用前核验实际dict，所有rank agree后原样forward。
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys
from source_first_logical_inputs import SPECS, verify

EXPECTED = '53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9'


def load_reference(reference):
    # Adapt the test function in memory, without editing installed/native/source files.
    st = runpy.run_path(reference)
    node = next(n for n in ast.parse(Path(reference).read_text()).body
                if isinstance(n, ast.FunctionDef) and n.name == 'diagnostic_calls')
    body = ast.get_source_segment(Path(reference).read_text(), node)
    marker = 'agree_check(trace.complete, args, rank)'
    if body.count(marker) != 1:
        raise AssertionError('Pinned ST complete call shape changed')
    replacement = """agree_check(lambda: trace.complete(
            raw_path=(directory / f'sample_{iteration:04d}.raw.json').resolve(),
            metadata=dict(rank=rank, iteration=iteration, world_size=world,
                          route_sha256=args.reference_route_sha256,
                          logical_sha256=EXPECTED, correctness='not_yet_verified',
                          native_revision='1038dbb4fdd16412d4bfa51ea93fa0e81d55ed21',
                          production_parent='3bcc45d9a1601d7e46a472120f4a5128f084d2b8',
                          diagnostic_only=True, clock_alignment=False)), args, rank)"""
    code = body.replace(marker, replacement)
    namespace = st['worker'].__globals__
    namespace['EXPECTED'] = EXPECTED
    exec(compile(code, reference + ':raw-first-adapter', 'exec'), namespace)
    st['diagnostic_calls'] = namespace['diagnostic_calls']
    return st


def check_native(tensors, rank, manifest, dataset, audit, label, torch):
    part = Path(audit) / label / f'rank_{rank:03d}'
    part.mkdir(parents=True, exist_ok=False)
    record = dict(rank=rank, logical_sha256=manifest['logical_sha256'], label=label, tensors={})
    for name in sorted(SPECS):
        tensor = tensors[name]
        dtype, shape, _ = SPECS[name]
        if str(tensor.dtype) != dtype or list(tensor.shape) != shape or not tensor.is_contiguous():
            raise AssertionError('Native tensor contract differs: ' + name)
        if tensor.device.type != 'npu':
            raise AssertionError('Native input must be on NPU: ' + name)
        data = tensor.detach().cpu().contiguous().view(torch.uint8).numpy().tobytes()
        expected = manifest['ranks'][rank]['tensors'][name]
        if len(data) != expected['bytes'] or hashlib.sha256(data).hexdigest() != expected['sha256']:
            raise AssertionError('Actual native input hash differs: ' + name)
        # Save actual bytes, never a copy of the fixture, for global framed rehash.
        (part / (name + '.bin')).write_bytes(data)
        record['tensors'][name] = dict(dtype=dtype, shape=shape, bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(), native_ptr=int(tensor.data_ptr()))
    (part / 'native-inputs.json').write_text(json.dumps(record, indent=2))
    return record


def worker(local_rank, args, reference, dataset, audit):
    st = load_reference(reference)
    helpers = runpy.run_path(str(Path(reference).with_name('test_dispatch.py')))
    import torch
    import torch_npu  # noqa: F401
    helpers['_import_installed_deep_ep']()
    from deep_ep._native import require_native
    native = require_native('source-first input audit')
    manifest = verify(dataset)
    if manifest['logical_sha256'] != EXPECTED:
        raise AssertionError('Unexpected logical manifest')
    original = native.dispatch_low_latency
    calls, profiles = 0, 0
    def checked(native_buffer, tensors, *launch_args):
        nonlocal calls, profiles
        profiled = tensors.get('ll_reference_profile') is not None
        if not calls or profiled:
            label = f'profile_{profiles:03d}' if profiled else 'initial'
            def inspect():
                if profiled and profiles >= 3:
                    raise AssertionError('Unexpected fourth profile')
                check_native(tensors, local_rank, manifest, dataset, audit, label, torch)
            # The ST has already initialized args.control_group/run_directory.
            # Byte mismatch stops all ranks before any native dispatch in this call.
            st['agree_check'](inspect, args, local_rank)
        calls += 1
        profiles += int(profiled)
        return original(native_buffer, tensors, *launch_args)
    native.dispatch_low_latency = checked
    try:
        st['worker'](local_rank, args)
        if profiles != 3:
            raise AssertionError('Expected exactly3 profiled native calls per rank')
    finally:
        native.dispatch_low_latency = original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference-script', type=Path, required=True)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--audit', type=Path, required=True)
    own, remaining = parser.parse_known_args()
    st = load_reference(str(own.reference_script))
    args = st['parse_args'](remaining)
    world, _, local = st['launch_config'](args, os.environ)
    st['validate_args'](args, world)
    if world != 16 or local is not None or args.num_processes != 16 or args.num_nodes != 1:
        raise ValueError('Requires local16-rank diagnostic')
    if not args.dispatch_only or not args.skip_perf_test or args.skip_check or args.clock_align or not args.ll_reference_profile or args.ll_timer_iters != 3:
        raise ValueError('Requires checked correctness-only reference3 captures')
    if (args.num_tokens, args.num_max_tokens_per_rank, args.hidden, args.num_topk,
        args.num_experts, args.dtype, args.fp8_scale_dtype, args.seed, args.route) != (32,256,3584,8,384,'fp8','int32',0,'normal'):
        raise ValueError('Requires fixed same-input BS32 contract')
    if sys.byteorder != 'little' or verify(own.dataset)['logical_sha256'] != EXPECTED:
        raise ValueError('Logical fixture identity differs')
    own.audit.mkdir(exist_ok=False)
    st['configure_endpoints'](args, os.environ)
    import torch.multiprocessing as mp
    mp.spawn(worker, args=(args, str(own.reference_script.resolve()),
             str(own.dataset.resolve()), str(own.audit.resolve())), nprocs=16, join=True)

if __name__ == '__main__':
    main()
