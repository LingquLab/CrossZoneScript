#!/usr/bin/env python3
# 功能：将八个 MPI 节点序号转换为正确性 worker 或 torchrun 的节点序号。
# 输出与 profiler 记录保存在本任务目录；性能窗口由 profile_full64.py 定义。
import argparse
import os
from pathlib import Path
import subprocess
import sys

parser = argparse.ArgumentParser()
parser.add_argument('phase', choices=('correctness', 'performance'))
parser.add_argument('--master', required=True)
parser.add_argument('--port', type=int, required=True)
parser.add_argument('--tilexr-port', type=int, required=True)
options = parser.parse_args()
node_rank = int(os.environ['PMI_RANK'])
assert 0 <= node_rank < 8
root = Path('/work')
environment = os.environ.copy()
if options.phase == 'correctness':
    environment.update(RANK=str(node_rank), WORLD_SIZE='8', MASTER_ADDR=options.master,
                       MASTER_PORT=str(options.tilexr_port))
    command = [sys.executable, str(root / 'DeepGEMM-Ascend-pr3/tests/test_mega_moe.py'),
        '--comm-backend', 'tilexr', '--dispatch-urma-write', '--op-mode', 'full',
        '--tilexr-source', '/work/TileXR-pr-268', '--tilexr-install', '/work/output/install',
        '--num-processes', '8', '--hidden', '5120', '--intermediate-hidden', '2304',
        '--num-experts', '384', '--num-topk', '6', '--num-tokens', '1024',
        '--num-shared-experts', '1', '--activation-clamp', '7', '--routing', 'balanced',
        '--low-latency', '1', '--combine-policy', 'urma-v0', '--clock-align', '0',
        '--skip-baseline', '--skip-prof', '--tilexr-rounds', '3',
        '--samples-dir', '/work/output/correctness']
else:
    command = [sys.executable, '-m', 'torch.distributed.run', '--nnodes=8', '--nproc-per-node=8',
        f'--node-rank={node_rank}', f'--master-addr={options.master}', f'--master-port={options.port}',
        '/work/runtime/profile_full64.py', '--output', '/work/output/performance',
        '--tilexr-port', str(options.tilexr_port)]
result = subprocess.run(command, env=environment, close_fds=False)
sys.exit(result.returncode)
