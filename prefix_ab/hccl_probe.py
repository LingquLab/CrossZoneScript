"""Minimal EP64 collective check before starting either measured arm."""
import sys
import torch
import torch.distributed as dist
import torch.multiprocessing as mp

sys.path.insert(0, '/deepep-test/timer-src/main-timer/tests')
from deep_gemm.testing.envs import init_dist


def worker(local):
    rank, world, group = init_dist(local, 8)
    assert world == 64
    x = torch.tensor([float(rank + 1)], dtype=torch.float32, device='npu')
    dist.all_reduce(x, group=group)
    torch.npu.synchronize()
    assert x.item() == 2080
    dist.barrier(group)
    dist.destroy_process_group()


if __name__ == '__main__':
    mp.spawn(worker, nprocs=8)
    print('EP64_HCCL_MIN_OK', flush=True)
