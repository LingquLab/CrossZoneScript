"""Run the pinned standalone worker without server-side plotting dependencies."""
import concurrent.futures
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time

root = Path('/root/ubx-intra-forward-aebbbdff8495')
source = root / 'source/experiments/intra_server_forward/run.py'
spec = importlib.util.spec_from_file_location('benchmark', source)
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)
worker = root / 'build/ubx_forward_worker'
kernel = root / 'build/ubx_intra_server_forward.o'
results = root / 'results'
results.mkdir(exist_ok=True)


def probe(device):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, text=True, timeout=12)
    idle = p.returncode == 0 and not re.search(r'Process id\s*:', p.stdout) and bool(re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)', p.stdout))
    return {'device': device, 'idle': idle, 'query_exit': p.returncode}


def free_port():
    for port in range(19200, 24000, 100):
        sockets = []
        try:
            for offset in (0, 16):
                s = socket.socket()
                sockets.append(s)
                s.bind(('127.0.0.1', port + offset))
            return port
        except OSError:
            continue
        finally:
            for s in sockets:
                s.close()
    raise RuntimeError('no free control/bootstrap port pair')


for repeat in range(1, 4):
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        devices = list(pool.map(probe, range(16)))
    assert all(d['idle'] for d in devices), 'NPU occupancy check did not confirm all devices idle: '+json.dumps(devices)
    output = results / ('run' + str(repeat))
    output.mkdir(exist_ok=False)
    port = free_port()
    state = {'revision': 'aebbbdff8495557db896c9e78eddb6ec30447b0e', 'tick_hz': 1000000000,
             'clock_synchronization': False, 'warmup': 10, 'measured': 50, 'devices': devices,
             'kernel_sha256': hashlib.sha256(kernel.read_bytes()).hexdigest(),
             'worker_sha256': hashlib.sha256(worker.read_bytes()).hexdigest(), 'port': port}
    (output / 'provenance.json').write_text(json.dumps(state, indent=2))
    processes = []
    with benchmark.Server(('127.0.0.1', port), benchmark.Handler) as server:
        server.gate = benchmark.Gate(str(port), nodes=16)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for rank in range(16):
                command = [str(worker), str(rank), str(port), str(kernel), str(output / ('rank'+str(rank)+'.jsonl')), '10', '50']
                with (output / ('rank'+str(rank)+'.log')).open('wb') as log:
                    processes.append(subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT))
            deadline = time.monotonic() + 180
            while any(p.poll() is None for p in processes):
                assert all(p.returncode in (None, 0) for p in processes), 'rank worker failed'
                assert time.monotonic() < deadline, 'rank workers timed out'
                time.sleep(0.1)
            assert all(p.returncode == 0 for p in processes), 'rank worker failed'
        finally:
            server.gate.abort('controller finished')
            for p in processes:
                if p.poll() is None:
                    p.terminate()
            for p in processes:
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
            server.shutdown()
            thread.join()
    summary = benchmark.summarize(output, 10, 50, 1000000000)
    (output / 'summary.json').write_text(json.dumps(summary, indent=2))
    print(json.dumps({'repeat': repeat, 'output': str(output), 'verified_rank_rounds': 16*4*60,
                      'cases': [{k: v for k, v in c.items() if k != 'per_rank'} for c in summary['cases']]}), flush=True)
