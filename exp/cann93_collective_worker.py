"""两卡基础 HCCL 功能诊断，不导入时钟模块或 DeepEP。"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import signal
import traceback


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='本轮诊断结果目录，无默认值')
    args = parser.parse_args()
    rank, local = int(os.environ['RANK']), int(os.environ['LOCAL_RANK'])
    path = args.output / ('rank-' + str(rank) + '.json')
    assert not path.exists() and int(os.environ['WORLD_SIZE']) == 2
    result = dict(rank=rank, pid=os.getpid(), status='failed', stage='import', cleanup={})
    torch = dist = reference = None
    selected = initialized = False
    def checkpoint():
        path.write_text(json.dumps(result))
    def interrupted(number, frame):
        raise InterruptedError('collective_probe_signal_' + str(number))
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        import torch
        import torch_npu
        import torch.distributed as dist
        files = {line.split()[-1] for line in Path('/proc/self/maps').read_text().splitlines()
            if line.split()[-1].startswith('/') and any(name in line.split()[-1]
                for name in ('libhcomm.so', 'libhccl.so', 'libhccl_fwk.so', 'libascendcl.so', 'libruntime.so'))}
        result['loaded_libraries'] = [dict(path=name, realpath=str(Path(name).resolve()),
            sha256=hashlib.sha256(Path(name).read_bytes()).hexdigest()) for name in sorted(files)]
        result['stage'] = 'init_default_group'
        checkpoint()
        torch.npu.set_device(local)
        selected = True
        dist.init_process_group(backend='hccl', timeout=datetime.timedelta(seconds=60),
            device_id=torch.device('npu', local))
        initialized = True
        result['stage'] = 'default_group_all_gather'
        checkpoint()
        tensor = torch.full((32,), rank + 1, device='npu:' + str(local), dtype=torch.int32)
        received = [torch.empty_like(tensor) for _ in range(2)]
        dist.all_gather(received, tensor)
        torch.npu.synchronize()
        assert all(torch.equal(row.cpu(), torch.full((32,), i + 1, dtype=torch.int32)) for i, row in enumerate(received))
        result['default_all_gather_passed'] = True
        result['stage'] = 'new_group_all_gather_object'
        checkpoint()
        reference = dist.new_group(backend='hccl', timeout=datetime.timedelta(seconds=60))
        objects = [None, None]
        dist.all_gather_object(objects, dict(rank=rank, payload='diagnostic'), group=reference)
        assert objects == [dict(rank=i, payload='diagnostic') for i in range(2)]
        torch.npu.synchronize()
        result.update(status='passed', stage='completed', reference_all_gather_object_passed=True)
    except BaseException as exc:
        result.update(error_type=type(exc).__name__, error=str(exc)[:500])
        traceback.print_exc()
    finally:
        if torch is not None and selected:
            try:
                torch.npu.synchronize()
                result['cleanup']['device_synchronized'] = True
            except BaseException as exc:
                result['cleanup']['synchronize_error'] = type(exc).__name__
        if reference is not None:
            try:
                dist.destroy_process_group(reference)
                result['cleanup']['reference_destroyed'] = True
            except BaseException as exc:
                result['cleanup']['reference_error'] = type(exc).__name__
        if initialized:
            try:
                dist.destroy_process_group()
                result['cleanup']['default_destroyed'] = True
            except BaseException as exc:
                result['cleanup']['default_error'] = type(exc).__name__
        result['cleanup_completed'] = result['cleanup'].get('device_synchronized') is True and result['cleanup'].get('default_destroyed') is True and (reference is None or result['cleanup'].get('reference_destroyed') is True)
        if not result['cleanup_completed']:
            result['status'] = 'failed'
        checkpoint()
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
