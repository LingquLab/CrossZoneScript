"""One BS public-API experiment; reuses exact previously validated native wheel."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import sys
import time

root = Path('/root/deepep-build-validation/ep16-combine-79daabf-b563-v1')
build = json.loads((root / 'build-result.json').read_text())
assert build['status'] == 'CPU_BUILD_PASS' and build['revision'] == '79daabf033849b4ca06510b3cda36d8f2ccd51ec'
audit = json.loads((root / 'device-e2e-v4/result-output-audit.json').read_text())
assert audit['audit_status'] == 'DEVICE_E2E_PASS_WITH_SHUTDOWN_WARNINGS'
batch = CONFIG['batch']
assert batch in (32, 64, 128)
run = root / ('api-perf-BS' + str(batch) + '-v2')
run.mkdir(exist_ok=False)
state = {'status': 'PREPARING', 'revision': build['revision'], 'wheel_sha256': build['wheel_sha256'],
         'host': '90.90.93.81', 'run': str(run), 'batch': batch, 'device_launch': False}

def save():
    (run / 'result.json').write_text(json.dumps(state, indent=2))

def occupancy(device):
    try:
        p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, text=True, timeout=10)
        idle = p.returncode == 0 and not re.search(r'Process id\s*:', p.stdout) and bool(re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', p.stdout))
        return {'device': device, 'idle': idle, 'exit_code': p.returncode}
    except Exception as exc:
        return {'device': device, 'idle': False, 'error_class': type(exc).__name__}

try:
    assert hashlib.sha256(Path(build['wheel']).read_bytes()).hexdigest() == build['wheel_sha256']
    source = root / 'source'
    assert subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip() == build['revision']
    worker = run / 'bench_worker.py'
    worker.write_text(WORKER_SOURCE)
    state['worker_sha256'] = hashlib.sha256(worker.read_bytes()).hexdigest()
    cache = run / 'jit-cache'
    cache.mkdir()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    state['shmem_endpoint'] = 'tcp://127.0.0.1:' + str(port)
    prefix = 'set -eo pipefail\nsource ' + shlex.quote(build['environment_script']) + ' >/dev/null\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nexport DEEPEP_NPU_ARCH=Ascend950\nexport EP_JIT_CACHE_DIR=' + shlex.quote(str(cache)) + '\nexport OMP_NUM_THREADS=1\nexport DEEPEP_LL_REFERENCE_PROFILE=OFF\nexport DEEPEP_TEST_PACKAGE_ROOT=' + shlex.quote(str(root / 'runtime/lib/python3.11/site-packages/deep_ep')) + '\nexport DEEPEP_SHMEM_ENDPOINT=' + shlex.quote(state['shmem_endpoint']) + '\nulimit -Sn 65536\n'
    argv = [build['python'], '-m', 'torch.distributed.run', '--standalone', '--nnodes=1', '--nproc-per-node=16',
            str(worker), '--bench-output-dir', str(run), '--source', str(source), '--batch', str(batch), '--samples', '100', '--blocks', '3']
    smoke = list(argv)
    smoke[smoke.index('--nproc-per-node=16')] = '--nproc-per-node=1'
    smoke.append('--help')
    with (run / 'launcher-smoke.log').open('wb') as log:
        checked = subprocess.run(['bash', '-c', prefix + shlex.join(smoke)], cwd=root,
                                 stdout=log, stderr=subprocess.STDOUT, timeout=60)
    assert checked.returncode == 0, 'Launcher argument smoke check failed; no benchmark launched'
    state['launcher_smoke_pass'] = True
    deadline = time.monotonic() + 120
    while True:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            state['pre_occupancy'] = list(pool.map(occupancy, range(16)))
        save()
        if all(item['idle'] for item in state['pre_occupancy']):
            break
        assert time.monotonic() < deadline, 'Busy or indeterminate device; no performance launch'
        time.sleep(5)
    state.update(status='RUNNING', device_launch=True)
    save()
    with (run / 'device.log').open('wb') as log:
        p = subprocess.Popen(['bash', '-c', prefix + 'exec ' + shlex.join(argv)], cwd=root, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        state['owned_pgid'] = p.pid
        save()
        try:
            p.wait(timeout=1500)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait(timeout=15)
            raise RuntimeError('Owned performance process group timed out')
    state['device_exit_code'] = p.returncode
    if p.returncode:
        lines = (run / 'device.log').read_text(errors='replace').splitlines()
        selected = []
        for line in lines:
            if any(tag in line for tag in ['error:', 'Error:', 'AssertionError', 'FAILED ', 'FATAL']):
                if line[:500] not in selected:
                    selected.append(line[:500])
        state['failure_excerpt'] = selected[:8]
        raise RuntimeError('Performance child failed; preserve log and do not replay')
    summary = json.loads((run / 'summary.json').read_text())
    assert summary['status'] == 'API_PERF_PASS' and summary['correctness_ranks'] == 16
    assert summary['samples_per_mode_phase'] == 300
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        state['post_occupancy'] = list(pool.map(occupancy, range(16)))
    assert all(item['idle'] for item in state['post_occupancy']), 'Post-run occupancy not fully idle'
    state.update(status='API_PERF_PASS', summary=summary)
except Exception as exc:
    state.update(status='FAILED', error=type(exc).__name__ + ': ' + str(exc)[:400])
save()
print(json.dumps(state, ensure_ascii=True))
sys.exit(0 if state['status'] == 'API_PERF_PASS' else 1)
