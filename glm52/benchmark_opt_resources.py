"""Read-only benchmark occupancy; sharing is limited to the authorized paused process identity."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
DEVICES = (0, 1, 2, 3, 4, 5, 6, 7)


def process_identity(pid):
    try:
        proc = Path('/proc') / str(pid)
        stat = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
        return {'state': stat[0], 'start_ticks': stat[19], 'uid': proc.stat().st_uid}
    except OSError:
        return None


def probe_devices(rank):
    assert rank in (0, 1)
    def probe(device):
        try:
            result = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, text=True, timeout=8)
        except subprocess.TimeoutExpired:
            return {'device': device, 'pids': [], 'allowed': False, 'state': 'indeterminate', 'probe_exit': 124}
        pids = sorted({int(value) for value in re.findall(r'Process id\s*:\s*(\d+)', result.stdout)})
        recognized = bool(re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', result.stdout))
        valid = result.returncode == 0 and (bool(pids) or recognized)
        identity = process_identity(1520434) if 1520434 in pids else None
        paused = identity == {'state': 'T', 'start_ticks': '53825697', 'uid': os.getuid()} if 1520434 in pids else None
        allowed = valid and all(rank == 1 and device == 0 and pid == 1520434 and paused for pid in pids)
        return {'device': device, 'pids': pids, 'allowed': bool(allowed), 'state': ('busy' if pids else 'idle') if valid else 'indeterminate', 'probe_exit': result.returncode, 'authorized_shared_pid_paused': paused}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(probe, DEVICES))


def main():
    receipt = json.loads((ROOT / 'prefill50-20261202-1/baseline-20261203-3/launch-receipt.json').read_text())
    boot = hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest()
    assert boot == receipt['boot_sha256']
    ranks = {'7b9445c32529261d46148d14375074c40d608ce042e849d100c1e334d639f28e': 0, 'd3f1f0200e979062374a2840f4c86d9dae2e30e7e7cd60f70dc59935844cef00': 1}
    rank = ranks[boot]
    devices = probe_devices(rank)
    print(json.dumps({'read_only': True, 'kernel_launch': False, 'rank': rank, 'observed_unix': time.time(), 'devices': devices, 'available': all(row['allowed'] for row in devices)}))


if __name__ == '__main__':
    main()
