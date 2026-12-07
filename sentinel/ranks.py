"""为已有 Sentinel 专用正确性测试启动八个 rank，保留各 rank 输出。"""
import os
from pathlib import Path
import socket
import subprocess
import sys
import time


binary, size, output = sys.argv[1:]
output = Path(output)
with socket.socket() as probe:
    probe.bind(('127.0.0.1', 0))
    port = probe.getsockname()[1]
environment = dict(os.environ, TILEXR_COMM_ID=f'127.0.0.1:{port}')
processes = []
files = []
try:
    for rank in range(8):
        log = (output / f'rank-{rank}.log').open('wb')
        files.append(log)
        processes.append(subprocess.Popen([binary, '8', str(rank), str(rank), size, '300', '1000'],
                                          stdout=log, stderr=subprocess.STDOUT, env=environment))
    while any(process.poll() is None for process in processes):
        if any(process.poll() not in (None, 0) for process in processes):
            raise RuntimeError('A dedicated correctness rank failed')
        time.sleep(0.2)
    assert all(process.returncode == 0 for process in processes)
    for rank in range(8):
        text = (output / f'rank-{rank}.log').read_text(errors='replace')
        assert f'rank={rank} rounds=300 peer_bytes={size}' in text
        assert 'initial_ff=passed output=passed restored=passed zero_payload=passed' in text
finally:
    for process in processes:
        if process.poll() is None:
            process.terminate()
    for process in processes:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    for log in files:
        log.close()
