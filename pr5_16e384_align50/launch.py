"""Container supervisor; compilation guard applies to torchrun and all worker children."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

TASK = Path(__file__).parent


def main():
    master, node, run_id = sys.argv[1:4]
    output = TASK / 'results' / run_id
    output.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(ASCEND_HOME_PATH=str(TASK / 'jit/runtime-cann'),
               ASCEND_TOOLKIT_HOME=str(TASK / 'jit/runtime-cann'),
               DG_JIT_CACHE_DIR=str(TASK / 'jit'),
               PYTHONPATH=str(TASK / 'snapshot') + ':' + str(TASK / 'snapshot/tests'),
               PR5_RUN_ID=run_id, PYTHONDONTWRITEBYTECODE='1',
               HCCL_SOCKET_IFNAME='enp35s0f2', GLOO_SOCKET_IFNAME='enp35s0f2',
               TILEXR_UDMA_ROOTINFO_PATH='/tmp/codex-pr5-ep32-948612e9/rootinfo-data/hccl_rootinfo.json',
               OMP_NUM_THREADS='1', HCCL_CONNECT_TIMEOUT='120', HCCL_EXEC_TIMEOUT='120')
    argv = [sys.executable, '-m', 'torch.distributed.run', '--nnodes=2', '--nproc-per-node=8',
            '--node-rank=' + node, '--master-addr=' + master, '--master-port=32647',
            str(TASK / 'worker.py')]
    with (output / ('node' + node + '-worker.log')).open('w') as log:
        proc = subprocess.Popen(argv, cwd=TASK / 'snapshot', env=env,
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        (output / ('node' + node + '-supervisor.json')).write_text(json.dumps(dict(pid=proc.pid, argv=argv)))
        try:
            code = proc.wait(timeout=600)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)
            code = 124
    (output / ('node' + node + '-exit.json')).write_text(json.dumps(dict(exit_code=code)))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
