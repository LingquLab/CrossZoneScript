"""Return per-device process occupancy without exporting npu-smi output."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import subprocess


DEVICES = tuple(range(8))


def occupancy(device):
    try:
        result = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                                capture_output=True, text=True, timeout=5,
                                env=dict(os.environ, LC_ALL='C'))
    except (OSError, subprocess.TimeoutExpired):
        return 'unknown'
    if result.returncode or not re.search(rf'(?mi)^\s*NPU ID\s*:\s*{device}\b', result.stdout):
        return 'unknown'
    return 'busy' if re.search(r'(?i)Process id\s*:', result.stdout) else 'idle'


def snapshot():
    with ThreadPoolExecutor(max_workers=len(DEVICES)) as pool:
        return list(pool.map(occupancy, DEVICES))


if __name__ == '__main__':
    print(json.dumps(snapshot()))
