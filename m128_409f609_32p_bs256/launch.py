"""Container supervisor for a prepared 32P BS256 case with runtime JIT disabled."""
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = Path(__file__).resolve().parent
CANN = '/usr/local/Ascend/cann-9.3.0.P257'
PODB_DEPS = '/home/hzy/test-runs/pr43-m128-podb-32p-p257-20261213/deps'


def expected_ccc_override(ready):
    m = re.search(r'CCC_OVERRIDE_OPTIONS:\s*(\S+)', ready['compiler_info']['version'])
    return m.group(1) if m else None


def main():
    branch, bs, mode, run_id, node, master_addr, port, pod_kind = sys.argv[1:]
    task = ROOT / branch
    ready = json.loads((task / 'jit' / 'prepared.json').read_text())
    output = ROOT / 'results' / run_id
    output.mkdir(parents=True, exist_ok=True)

    env = {k: v for k, v in os.environ.items() if not k.startswith('DG_JIT_')}
    ccc_val = expected_ccc_override(ready)
    if ccc_val is None:
        env.pop('CCC_OVERRIDE_OPTIONS', None)
    else:
        env['CCC_OVERRIDE_OPTIONS'] = ccc_val

    py_paths = [str(task / 'snapshot'), str(task / 'snapshot' / 'tests')]
    if pod_kind == 'B':
        py_paths.append(PODB_DEPS)

    dev_log_dir = output / 'device-logs' / f'node{node}'
    tmp_dir = output / 'tmp' / f'node{node}'
    dev_log_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    env.update(
        ASCEND_HOME_PATH=str(task / 'jit' / 'runtime-cann'),
        ASCEND_TOOLKIT_HOME=str(task / 'jit' / 'runtime-cann'),
        DG_JIT_CACHE_DIR=str(task / 'jit'),
        DG_JIT_WITH_LINEINFO='0',
        DG_JIT_KERNEL_DEBUG_INFO='0',
        DG_JIT_DUMP_ASM='0',
        PYTHONPATH=':'.join(py_paths),
        PYTHONDONTWRITEBYTECODE='1',
        PYTHONUNBUFFERED='1',
        HCCL_SOCKET_IFNAME='=bond0.700',
        GLOO_SOCKET_IFNAME='bond0.700',
        HCCL_HOST_SOCKET_PORT_RANGE='auto',
        HCCL_CONNECT_TIMEOUT='180',
        HCCL_EXEC_TIMEOUT='180',
        OMP_NUM_THREADS='1',
        TMPDIR=str(tmp_dir),
        ASCEND_PROCESS_LOG_PATH=str(dev_log_dir),
    )
    env['LD_LIBRARY_PATH'] = CANN + '/tools/hcc/aarch64-target-linux-gnu/lib64:' + env.get('LD_LIBRARY_PATH', '')

    argv = [
        sys.executable, '-m', 'torch.distributed.run',
        '--nnodes=4', '--nproc-per-node=8',
        '--node-rank=' + node,
        '--master-addr=' + master_addr,
        '--master-port=' + port,
        str(RUNTIME / 'worker.py'), branch, bs, mode, run_id,
    ]
    with (output / f'node{node}-worker.log').open('w') as log:
        proc = subprocess.Popen(
            argv, cwd=task / 'snapshot', env=env,
            stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        )
        (output / f'node{node}-supervisor.json').write_text(json.dumps({
            'pid': proc.pid, 'argv': argv, 'run_id': run_id, 'started_at_epoch': time.time(),
        }))

        def stop(*unused):
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=10)

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        began = time.monotonic()
        while True:
            try:
                code = proc.wait(timeout=1)
                break
            except subprocess.TimeoutExpired:
                pass
            if (output / 'abort-request.json').exists() or time.monotonic() - began > 600:
                stop()
                code = 124
                break
    (output / f'node{node}-exit.json').write_text(json.dumps({'exit_code': code}))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
