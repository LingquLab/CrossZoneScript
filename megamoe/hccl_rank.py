#!/usr/bin/env python3
# 功能：保存本 rank 的一次 HCCL Test 输出与退出状态；保留 Hydra 的 PMI 文件描述符。
import json
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

rank = int(os.environ['PMI_RANK'])
parser = argparse.ArgumentParser()
parser.add_argument('--environment-id', required=True)
options = parser.parse_args()
assert re.fullmatch(r'[0-9a-f]{64}', options.environment_id)
directory = Path('/work/runtime/hccl-qualifications') / options.environment_id
directory.mkdir(parents=True, exist_ok=True)
record = directory / f'rank{rank:04d}.json'
assert not record.exists(), '该 rank 的 HCCL Test 已尝试；先检查保存结果'
command = ['/opt/hccl_test/bin/all_reduce_test', '-a', 'aiv_only', '-p', '8',
           '-b', '8K', '-e', '8K', '-n', '1', '-w', '0', '-d', 'fp32', '-o', 'sum', '-c', '2']
report = dict(rank=rank, expected_world_size=64, expected_local_device=rank % 8,
              environment_id=options.environment_id, command=command, status='RUNNING',
              npu_launch_attempted=True)
record.write_text(json.dumps(report, indent=2))
log = directory / f'rank{rank:04d}.log'
try:
    with log.open('w') as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT,
                                close_fds=False, timeout=400)
    report.update(exit_code=result.returncode, status='EXITED')
except subprocess.TimeoutExpired:
    report.update(exit_code=None, status='TIMED_OUT')
lines = log.read_text(errors='replace').splitlines()
report['correctness_success_lines'] = [line[:300] for line in lines if re.search(r'\|\s*success\s*$', line)][:3]
report['explicit_hccl_failure'] = any('hccl interface return err' in line.lower() or
                                    'hccl_op_base execute failed' in line.lower() for line in lines)
report['error_lines'] = [line[:350] for line in lines if any(word in line.lower() for word in
    ('hccl interface return err', 'hccl_op_base execute failed', 'error', 'fail')) and
    not any(word in line.lower() for word in ('password', 'secret', 'authorization', '://'))][:3]
record.write_text(json.dumps(report, indent=2))
print(json.dumps(dict(rank=rank, exit_code=report['exit_code'], status=report['status'])), flush=True)
sys.exit(report['exit_code'] if report['exit_code'] is not None else 124)
