"""Clean authorized .83 occupants, alternate three A/B pairs, and verify actual card mappings."""
import concurrent.futures
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time

root = Path('/root/ubx-interference-first12-8313b9fb95d0')
revision = '8313b9fb95d01d0e8dcf3e957581083fad290e55'
experiment = root / 'source/experiments/intra_server_forward'
sys.path.insert(0, str(experiment))
spec = importlib.util.spec_from_file_location('interference', experiment / 'interference.py')
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)
hashes = json.loads((root / 'build-hashes.json').read_text())
assert all(hashlib.sha256((root / 'build' / name).read_bytes()).hexdigest() == digest for name, digest in hashes.items())


def query(device):
    result = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, text=True, timeout=12)
    assert result.returncode == 0 and re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', result.stdout)
    return {'device': device, 'pids': [int(value) for value in re.findall(r'Process id:\s*([0-9]+)', result.stdout)]}


def inventory():
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(query, range(16)))


def identity(pid):
    try:
        fields = Path('/proc/' + str(pid) + '/stat').read_text().rpartition(')')[2].split()
        return int(fields[1]), fields[19]
    except FileNotFoundError:
        return None


# Stop only training launchers proven to be ancestors of current NPU occupants.
launchers = {}
for leaf in {pid for row in inventory() for pid in row['pids']}:
    pid = leaf
    for depth in range(5):
        state = identity(pid)
        if state is None or pid <= 1:
            break
        proc = Path('/proc/' + str(pid))
        try:
            comm = (proc / 'comm').read_text().strip()
            args = (proc / 'cmdline').read_bytes().decode(errors='replace').split('\0')
        except FileNotFoundError:
            break
        if comm == 'pt_elastic' or any(value.endswith('/fp8_perf.sh') or value == 'fp8_perf.sh' for value in args):
            launchers[pid] = (state, comm)
        pid = state[0]
assert os.getpid() not in launchers and os.getppid() not in launchers
cleanup = []
for sig in (signal.SIGTERM, signal.SIGKILL):
    for pid, (state, comm) in launchers.items():
        if identity(pid) == state:
            try:
                os.kill(pid, sig)
                cleanup.append({'pid': pid, 'comm': comm, 'signal': int(sig)})
            except ProcessLookupError:
                pass
    if sig == signal.SIGTERM:
        time.sleep(2)
(root / 'launcher-cleanup.json').write_text(json.dumps(cleanup, indent=2))
with (root / 'cleanup.stdout.log').open('wb') as out, (root / 'cleanup.stderr.log').open('wb') as err:
    subprocess.run(['python3', str(root / 'remote_cleanup.py'), str(root)], stdout=out, stderr=err, check=True, timeout=130)


def free_port():
    for port in range(19400, 32000, 100):
        sockets = []
        try:
            for offset in (0, 16):
                sock = socket.socket()
                sockets.append(sock)
                sock.bind(('127.0.0.1', port + offset))
            return port
        except OSError:
            continue
        finally:
            for sock in sockets:
                sock.close()
    raise RuntimeError('no free control/bootstrap ports')


result = {'revision': revision, 'root': str(root), 'host': '90.90.93.83', 'hashes': hashes,
          'foreground_devices': list(range(12)), 'background_devices': list(range(12, 16)),
          'background_rounds_per_sample': 128, 'aiv_per_rank': 1, 'clock_synchronization': False,
          'tick_hz': 1000000000, 'warmup': 10, 'measured': 50, 'order': [],
          'median_us': {'baseline': [], 'loaded': []}, 'p95_us': {'baseline': [], 'loaded': []},
          'verified_rank_rounds': 0}
for repeat in range(1, 4):
    for mode in (('baseline', 'loaded') if repeat % 2 else ('loaded', 'baseline')):
        output = root / 'results' / ('run' + str(repeat)) / mode
        if not (output / 'summary.json').is_file():
            devices = inventory()
            assert all(not row['pids'] for row in devices), 'NPU occupancy before cohort: ' + json.dumps(devices)
            port = free_port()
            command = ['python3', str(experiment / 'interference.py'), '--mode', mode,
                       '--target', 'first12', '--build', str(root / 'build'), '--output', str(output), '--port', str(port), '--tick-hz', '1000000000']
            label = 'run' + str(repeat) + '-' + mode
            with (root / (label + '.stdout.log')).open('wb') as out, (root / (label + '.stderr.log')).open('wb') as err:
                job = subprocess.Popen(command, stdout=out, stderr=err, start_new_session=True)
                try:
                    assert job.wait(timeout=200) == 0, 'cohort failed; inspect ' + label + ' logs'
                finally:
                    if job.poll() is None:
                        os.killpg(job.pid, signal.SIGTERM)
                        try:
                            job.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            os.killpg(job.pid, signal.SIGKILL)
                            job.wait()
            (output / 'provenance.json').write_text(json.dumps({'revision': revision, 'hashes': hashes,
                'idle_before': devices, 'port': port, 'mode': mode, 'repeat': repeat}, indent=2))
        summary = benchmark.summarize(output, 10, 50, mode == 'loaded', 1000000000, 'first12')
        saved = json.loads((output / 'summary.json').read_text())
        assert saved == summary
        assert json.loads((output / 'provenance.json').read_text())['hashes'] == hashes
        physical = list(range(16)) if mode == 'loaded' else list(range(12))
        for rank, device in enumerate(physical):
            assert re.search(r'rank ' + str(rank) + '/' + str(len(physical)) + r' running devId:\s*' + str(device) + r'(?:\s|$)',
                             (output / ('rank' + str(rank) + '.log')).read_text())
        result['order'].append([repeat, mode])
        result['median_us'][mode].append([round(case['slowest_rank_receive_us']['median'], 4) for case in summary['cases']])
        result['p95_us'][mode].append([round(case['slowest_rank_receive_us']['p95'], 4) for case in summary['cases']])
        result['verified_rank_rounds'] += summary['verified_rank_rounds']
assert result['verified_rank_rounds'] == 20160
(root / 'verified-interference-results.json').write_text(json.dumps(result, indent=2))
print(json.dumps(result, separators=(',', ':')))
