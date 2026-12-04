"""基础 HCCL 功能诊断，默认两卡；不导入时钟模块或 DeepEP。"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import traceback


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='本轮诊断结果目录，无默认值')
    parser.add_argument('--expected-world', type=int, default=2, help='预期 rank 数，默认 2')
    parser.add_argument('--payload-bytes', type=int, help='显式测试 uint8 载荷字节数；默认沿用 32 个 int32')
    parser.add_argument('--expected-runtime-root', type=Path, help='显式校验加载的 CANN 路径，默认不增加路径约束')
    args = parser.parse_args()
    rank, local = int(os.environ['RANK']), int(os.environ['LOCAL_RANK'])
    path = args.output / ('rank-' + str(rank) + '.json')
    world = int(os.environ['WORLD_SIZE'])
    assert not path.exists() and world == args.expected_world and 1 < world <= 255
    assert args.payload_bytes is None or args.payload_bytes > 0
    result = dict(rank=rank, pid=os.getpid(), run_id=args.output.name, status='failed', stage='import', cleanup={}, samples=[],
                  world=world, collective_attempted=False, correctness_passed=False)
    torch = dist = reference = None
    selected = initialized = False
    cleaning_up = False
    def checkpoint():
        path.write_text(json.dumps(result))
    def interrupted(number, frame):
        if cleaning_up:
            result['cleanup']['interrupted_by_signal'] = number
            checkpoint()
            return
        raise InterruptedError('collective_probe_signal_' + str(number))
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        import torch
        import torch_npu
        import torch.distributed as dist
        result['business_modules_loaded'] = [name for name in ('deep_ep', 'exp_clock_pr1') if name in sys.modules]
        assert not result['business_modules_loaded'], 'business_module_imported_in_collective_probe'
        files = {line.split()[-1] for line in Path('/proc/self/maps').read_text().splitlines()
            if line.split()[-1].startswith('/') and any(name in line.split()[-1]
                for name in ('libhcomm.so', 'libhccl.so', 'libhccl_fwk.so', 'libascendcl.so', 'libruntime.so'))}
        result['loaded_libraries'] = [dict(path=name, realpath=str(Path(name).resolve()),
            sha256=hashlib.sha256(Path(name).read_bytes()).hexdigest()) for name in sorted(files)]
        if args.expected_runtime_root is not None:
            assert files and all(Path(name).resolve().is_relative_to(args.expected_runtime_root.resolve()) for name in files), 'unexpected_collective_runtime_library'
        result['stage'] = 'init_default_group'
        checkpoint()
        torch.npu.set_device(local)
        selected = True
        dist.init_process_group(backend='hccl', timeout=datetime.timedelta(seconds=60),
            device_id=torch.device('npu', local))
        initialized = True
        result['stage'] = 'default_group_all_gather'
        checkpoint()
        tensor = torch.full((args.payload_bytes or 32,), rank + 1, device='npu:' + str(local),
                            dtype=torch.uint8 if args.payload_bytes is not None else torch.int32)
        result.update(collective_attempted=True, payload_bytes=tensor.numel() * tensor.element_size())
        checkpoint()
        received = [torch.empty_like(tensor) for _ in range(world)]
        dist.all_gather(received, tensor)
        torch.npu.synchronize()
        assert all(torch.equal(row.cpu(), torch.full(tensor.shape, i + 1, dtype=tensor.dtype)) for i, row in enumerate(received))
        result['default_all_gather_passed'] = True
        result['stage'] = 'new_group_all_gather_object'
        checkpoint()
        reference = dist.new_group(backend='hccl', timeout=datetime.timedelta(seconds=60))
        if args.payload_bytes is not None:
            result['stage'] = 'reference_group_all_gather'
            checkpoint()
            dist.all_gather(received, tensor, group=reference)
            torch.npu.synchronize()
            assert all(torch.equal(row.cpu(), torch.full(tensor.shape, i + 1, dtype=tensor.dtype)) for i, row in enumerate(received))
            result['reference_all_gather_passed'] = True
        result['stage'] = 'reference_group_all_gather_object'
        checkpoint()
        objects = [None] * world
        dist.all_gather_object(objects, dict(rank=rank, payload='diagnostic'), group=reference)
        assert objects == [dict(rank=i, payload='diagnostic') for i in range(world)]
        torch.npu.synchronize()
        result.update(status='passed', stage='completed', reference_all_gather_object_passed=True, correctness_passed=True)
    except BaseException as exc:
        result.update(error_type=type(exc).__name__, error=str(exc)[:500])
        traceback.print_exc()
    finally:
        cleaning_up = True
        result['cleanup_started'] = True
        checkpoint()
        if torch is not None and selected:
            try:
                torch.npu.synchronize()
                result['cleanup']['device_synchronized'] = True
            except BaseException as exc:
                result['cleanup']['synchronize_error'] = type(exc).__name__
            checkpoint()
        if reference is not None:
            try:
                dist.destroy_process_group(reference)
                result['cleanup']['reference_destroyed'] = True
            except BaseException as exc:
                result['cleanup']['reference_error'] = type(exc).__name__
            checkpoint()
        if initialized:
            try:
                dist.destroy_process_group()
                result['cleanup']['default_destroyed'] = True
            except BaseException as exc:
                result['cleanup']['default_error'] = type(exc).__name__
            checkpoint()
        result['cleanup_completed'] = result['cleanup'].get('device_synchronized') is True and result['cleanup'].get('default_destroyed') is True and (reference is None or result['cleanup'].get('reference_destroyed') is True)
        if not result['cleanup_completed']:
            result['status'] = 'failed'
        checkpoint()
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
