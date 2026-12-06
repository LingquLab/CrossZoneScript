"""Single isolated 16-rank correctness launch; fresh occupancy gate and owned cleanup."""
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
assert build['status'] == 'CPU_BUILD_PASS'
assert build['revision'] == '79daabf033849b4ca06510b3cda36d8f2ccd51ec'
previous = json.loads((root / 'device-e2e-v3/result.json').read_text())
assert previous['status'] == 'FAILED' and previous['device_exit_code'] == 1
assert any('event.py:85: AssertionError' in line for line in previous.get('failure_excerpt', []))
if previous.get('owned_pgid'):
    try:
        os.killpg(previous['owned_pgid'], 0)
    except ProcessLookupError:
        pass
    else:
        raise RuntimeError('Previous owned process group still exists; do not launch another test')
run = root / 'device-e2e-v4'
run.mkdir(exist_ok=False)
state = {'revision': build['revision'], 'host': '90.90.93.81', 'run': str(run), 'status': 'PREPARING', 'device_launch': False}

def save():
    (run / 'result.json').write_text(json.dumps(state, indent=2))

def probe(device):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, text=True, timeout=10)
    idle = p.returncode == 0 and not re.search(r'Process id\s*:', p.stdout) and bool(re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', p.stdout))
    return {'device': device, 'idle': idle, 'exit_code': p.returncode}

try:
    source = root / 'source'
    assert subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip() == build['revision']
    assert hashlib.sha256(Path(build['wheel']).read_bytes()).hexdigest() == build['wheel_sha256']
    test_revision = 'fc18925cb62a58836a569fe28f895f94942a6a34'
    with (run / 'test-fetch.log').open('wb') as log:
        p = subprocess.run(['git', 'fetch', 'origin', test_revision], cwd=source,
                           stdout=log, stderr=subprocess.STDOUT, timeout=120,
                           env=dict(os.environ, GIT_TERMINAL_PROMPT='0'))
    assert p.returncode == 0, 'Pinned test fixture fetch failed'
    changed = subprocess.check_output(['git', '-C', str(source), 'diff', '--name-only', build['revision'], test_revision], text=True).splitlines()
    assert changed == ['tests/elastic/test_ep16_ubx_combine_device.py'], 'Production code must match installed wheel exactly'
    fixture = run / 'test-source'
    with (run / 'test-worktree.log').open('wb') as log:
        p = subprocess.run(['git', 'worktree', 'add', '--detach', str(fixture), test_revision], cwd=source,
                           stdout=log, stderr=subprocess.STDOUT, timeout=30)
    assert p.returncode == 0
    state['test_revision'] = test_revision
    state['production_diff_from_wheel'] = []
    py = build['python']
    cache = run / 'jit-cache'
    cache.mkdir()
    prefix = 'set -eo pipefail\nsource ' + shlex.quote(build['environment_script']) + ' >/dev/null\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nexport DEEPEP_NPU_ARCH=Ascend950\nexport EP_JIT_CACHE_DIR=' + shlex.quote(str(cache)) + '\nexport OMP_NUM_THREADS=1\nexport DEEPEP_LL_REFERENCE_PROFILE=OFF\nulimit -Sn 65536\n'
    with socket.socket() as endpoint_socket:
        endpoint_socket.bind(('127.0.0.1', 0))
        endpoint_port = endpoint_socket.getsockname()[1]
    state['shmem_endpoint'] = 'tcp://127.0.0.1:' + str(endpoint_port)
    prefix += 'export DEEPEP_TEST_PACKAGE_ROOT=' + shlex.quote(str(root / 'runtime/lib/python3.11/site-packages/deep_ep')) + '\n'
    prefix += 'export DEEPEP_SHMEM_ENDPOINT=' + shlex.quote(state['shmem_endpoint']) + '\n'
    identity = "import pathlib,pytest,torch,torch_npu,deep_ep; assert pathlib.Path(deep_ep.__file__).is_relative_to(pathlib.Path('" + str(root / 'runtime') + "')); assert not torch.npu.is_initialized(); from deep_ep._runtime import endpoint; assert endpoint(); print('INSTALLED_WHEEL_PYTEST_ENDPOINT_READY')"
    with (run / 'prerequisites.log').open('wb') as log:
        p = subprocess.run(['bash', '-c', prefix + shlex.join([py, '-c', identity])], cwd=root, stdout=log, stderr=subprocess.STDOUT, timeout=60)
    assert p.returncode == 0, 'Installed-wheel/pytest prerequisite failed'
    state['previous_pre_occupancy'] = previous.get('pre_occupancy')
    deadline = time.monotonic() + 120
    while True:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            state['pre_occupancy'] = list(pool.map(probe, range(16)))
        save()
        if all(x['idle'] for x in state['pre_occupancy']):
            break
        assert time.monotonic() < deadline, 'NPU busy or indeterminate after bounded wait; device launch blocked'
        time.sleep(5)
    state.update(status='RUNNING', device_launch=True)
    save()
    argv = [py, '-m', 'torch.distributed.run', '--standalone', '--nnodes=1', '--nproc-per-node=16', '-m', 'pytest', '--import-mode=importlib', '-q', '-x', '-s', str(fixture / 'tests/elastic/test_ep16_ubx_combine_device.py'), '--run-device', '--device-capabilities=elastic-expanded,elastic-fp8,elastic-combine']
    with (run / 'device.log').open('wb') as log:
        p = subprocess.Popen(['bash', '-c', prefix + 'exec ' + shlex.join(argv)], cwd=root, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        state['owned_pgid'] = p.pid
        save()
        try:
            p.wait(timeout=900)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait(timeout=15)
            raise RuntimeError('Owned E2E process group timed out; test failed')
    state['device_exit_code'] = p.returncode
    lines = (run / 'device.log').read_text(errors='replace').splitlines()
    if p.returncode:
        hits = [i for i, line in enumerate(lines) if any(x in line for x in ['error:', 'Error:', 'RuntimeError:', 'AssertionError', 'FAILED ', 'FATAL', 'SIGSEGV'])]
        first = hits[0] if hits else max(0, len(lines)-6)
        state['failure_excerpt'] = lines[max(0, first-1):first+6]
        raise RuntimeError('16-rank E2E failed; inspect saved device log')
    clean_output = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', '\n'.join(lines))
    summaries = re.findall(r'(?<![0-9])1 passed\b', clean_output)
    assert len(summaries) == 16, 'Require every rank to execute and pass the device test (no skips)'
    state['passed_rank_count'] = len(summaries)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        state['post_occupancy'] = list(pool.map(probe, range(16)))
    assert all(x['idle'] for x in state['post_occupancy']), 'Post-run occupancy not fully idle'
    state['status'] = 'DEVICE_E2E_PASS'
except Exception as exc:
    state.update(status='FAILED', error=type(exc).__name__ + ': ' + str(exc)[:400])
    if not state.get('device_launch'):
        path = run / 'prerequisites.log'
        if path.is_file():
            state['failure_excerpt'] = path.read_text(errors='replace').splitlines()[-7:]
save()
print(json.dumps(state, ensure_ascii=True))
sys.exit(0 if state['status'] == 'DEVICE_E2E_PASS' else 1)
