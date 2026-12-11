"""由各节点 torchrun 启动，直接校验 NPU AllReduce；本进程拥有并收尾 HCCL 进程组，不调用 SSH。"""
import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
import re
import resource
import signal
import socket


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='本节点实验结果目录')
    parser.add_argument('--expected-world-size', type=int, choices=(8, 16), default=16,
                        help='预期总 rank 数，默认双机 16；单机为 8')
    args = parser.parse_args()
    rank = int(os.environ['RANK'])
    local = int(os.environ['LOCAL_RANK'])
    world = int(os.environ['WORLD_SIZE'])
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / ('allreduce-rank-' + str(rank) + '.json')
    result = dict(rank=rank, local_rank=local, world_size=world, pid=os.getpid(),
                  hostname=socket.gethostname(), status='failed', cleanup='unconfirmed',
                  stage='import', memlock=list(resource.getrlimit(resource.RLIMIT_MEMLOCK)), checks=[])
    dist = None

    def save():
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(result, indent=2), encoding='utf-8')
        temporary.replace(path)

    def interrupted(signum, frame):
        raise RuntimeError('Received signal ' + str(signum))

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, interrupted)
    save()
    try:
        import torch
        import torch_npu
        result['versions'] = dict(torch=str(torch.__version__), torch_npu=str(torch_npu.__version__))
        result['environment'] = {key: os.environ.get(key) for key in (
            'MASTER_ADDR', 'MASTER_PORT', 'HCCL_SOCKET_IFNAME', 'HCCL_OP_EXPANSION_MODE',
            'HCCL_CONNECT_TIMEOUT', 'HCCL_EXEC_TIMEOUT', 'LD_PRELOAD', 'LD_AUDIT')}
        assert world == args.expected_world_size and 0 <= rank < world and 0 <= local < 8 and rank % 8 == local, 'Unexpected rank topology'
        torch.npu.set_device(local)
        result['device'] = local
        dist = torch.distributed
        result['stage'] = 'init_process_group'
        save()
        dist.init_process_group('hccl', init_method='env://', rank=rank, world_size=world,
                                timeout=timedelta(seconds=120))
        for elements in (1, 1024, 65536):
            for iteration in range(3):
                value = torch.full((elements,), float((rank + 1) * (iteration + 1)),
                                   dtype=torch.float32, device='npu:' + str(local))
                expected = world * (world + 1) // 2 * (iteration + 1)
                result['stage'] = 'all_reduce'
                result['active_case'] = dict(elements=elements, iteration=iteration)
                save()
                dist.all_reduce(value, op=dist.ReduceOp.SUM)
                result['stage'] = 'synchronize'
                torch.npu.synchronize()
                result['stage'] = 'check'
                passed = bool(torch.equal(value, torch.full_like(value, expected)))
                result['checks'].append(dict(elements=elements, iteration=iteration, expected=expected,
                                             first_value=float(value[0].item()), passed=passed))
                assert passed, 'AllReduce SUM mismatch'
                save()
        result.update(status='passed', stage='completed')
    except Exception as error:
        result['error'] = type(error).__name__ + ': ' + str(error)[:2400]
    finally:
        if result['status'] != 'passed' and rank in (0, 8):
            logs = []
            directory = Path.home() / 'ascend/log/debug/plog'
            try:
                for log in sorted(directory.glob('plog-' + str(os.getpid()) + '_*'))[-2:]:
                    with log.open('rb') as stream:
                        lines = stream.read(1000000).decode('utf-8', 'replace').splitlines()
                    logs.append(dict(path=str(log), first_errors=[line[:450] for line in lines
                                     if re.search(r'\bERROR\b', line)][:8]))
            except OSError as error:
                result['plog_read_error'] = str(error)[:300]
            result['plog_errors'] = logs
        save()
        try:
            if dist is not None and dist.is_initialized():
                dist.destroy_process_group()
            result['cleanup'] = 'completed'
        except Exception as error:
            result.update(cleanup='failed', cleanup_error=type(error).__name__ + ': ' + str(error)[:600])
        save()
        print('TORCH_NPU_ALLREDUCE_RANK ' + json.dumps(result), flush=True)
    return 0 if result['status'] == 'passed' and result['cleanup'] == 'completed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
