"""Run one task-owned EP64 node in the existing runc container, in the foreground."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import re
import subprocess
import time


LEGACY = Path('/tmp/codex-pr3-fw1-d7a9c0e-ep64-bs256-t1-20261216')
ROOT = Path('/tmp/pr3-recvbench-20261217-pr1-reduce-r1')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--node', type=int, choices=range(8), required=True)
    parser.add_argument('--variant', choices=('candidate',), required=True)
    parser.add_argument('--master-port', type=int, required=True)
    parser.add_argument('--tilexr-port', type=int, required=True)
    parser.add_argument('--worker-sha256', required=True)
    parser.add_argument('--attempt',type=int,required=True)
    parser.add_argument('--deadline',type=float,required=True)
    args = parser.parse_args()
    assert 1 <= args.attempt <= 999
    if time.time() >= args.deadline:
        print(json.dumps(dict(status='GOAL_EXPIRED',npu_workload_started=False)));return
    run = ROOT / f'run-candidate-reduce-{args.attempt:03d}'
    assert not run.exists(), 'Run directory exists; inspect prior effects before recovery'
    distributed = json.loads((ROOT / 'build/runtime-distributed.json').read_text())
    assert distributed['status'] == 'PASS'
    worker = ROOT / 'recvbench-pr1d-worker.py'
    assert hashlib.sha256(worker.read_bytes()).hexdigest() == args.worker_sha256
    source = ROOT / args.variant
    cache = ROOT / 'jit' / args.variant
    cache.mkdir(parents=True, exist_ok=True)
    (ROOT / 'tmp').mkdir(exist_ok=True)
    (ROOT / 'torch-extensions').mkdir(exist_ok=True)
    reference = Path('/tmp/pr3-recvbench-20261217-ep64-r2/reference-balanced-01')
    if args.variant == 'candidate':
        for rank in range(args.node * 8, args.node * 8 + 8):
            records = json.loads((reference / f'rank{rank:04d}/complete.json').read_text())
            assert len(records) == 5 and all(row['status'] == 'PASS' for row in records)
    run.mkdir()
    environment = dict(os.environ)
    environment.update(HCCL_SOCKET_IFNAME='bond0.700', HCCL_IF_IP='7.248.102.' + str(57 + args.node),
        ASCEND_LAUNCH_BLOCKING='0', OMP_NUM_THREADS='1', MAX_JOBS='1', HCCL_NPU_SOCKET_PORT_RANGE='auto')
    command = ['/opt/pr3/venv/bin/python3', '-m', 'torch.distributed.run', '--nnodes=8',
        '--nproc-per-node=8', '--node-rank=' + str(args.node), '--master-addr=7.248.102.57',
        '--master-port=' + str(args.master_port), str(worker), '--output', str(run),
        '--tilexr-port', str(args.tilexr_port), '--source', str(source),
        '--tilexr-source', str(LEGACY / 'TileXR'), '--tilexr-install', str(LEGACY / 'sdk-install'),
        '--timer', '1', '--host-compatibility-file', str(ROOT / 'host-compatibility.json'),
        '--variant', args.variant, '--reference-root', str(reference)]
    # env.sh has the qualified CANN/compiler paths. Override only task-owned module/cache paths afterwards.
    shell = ('source "$1"; shift; export HCCL_NPU_SOCKET_PORT_RANGE=auto; export PYTHONPATH="$1:$1/tests"; shift; '
        'export DG_JIT_CACHE_DIR="$1"; shift; export TMPDIR="$1/tmp" TORCH_EXTENSIONS_DIR="$1/torch-extensions"; shift; exec "$@"')
    argv = ['bash', '-c', shell, 'recvbench-node', str(LEGACY / 'env.sh'), str(source), str(cache), str(ROOT), *command]
    receipt = dict(node=args.node, variant=args.variant, pid=os.getpid(), utc=time.time(),
        worker_sha256=args.worker_sha256, hccl_npu_socket_port_range=environment['HCCL_NPU_SOCKET_PORT_RANGE'], npu_workload_started=True)
    (run / 'launch-started.json').write_text(json.dumps(receipt, indent=2))
    timed_out = False
    stop_reason = None
    with (run / 'torchrun.stdout').open('wb') as out, (run / 'torchrun.stderr').open('wb') as err:
        process = subprocess.Popen(argv, env=environment, stdout=out, stderr=err, start_new_session=True)
        try:
            code = process.wait(timeout=max(.1,min(1800.,args.deadline-time.time())))
        except subprocess.TimeoutExpired:
            timed_out = True
            stop_reason = 'goal_deadline' if time.time() >= args.deadline else 'node_timeout'
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=15)
            code = 124
    stderr_text=(run/'torchrun.stderr').read_text(errors='replace')
    externally_killed=not timed_out and (code < 0 or bool(re.search(r'got signal:\s*(?:9|15)\b|SignalException:|exitcode\s*:\s*-(?:9|15)\b',stderr_text)))
    ranks = []
    for rank in range(args.node * 8, args.node * 8 + 8):
        path = run / f'rank{rank:04d}'
        progress = path / 'progress.json'
        row = dict(rank=rank, progress=json.loads(progress.read_text()) if progress.exists() else None,
            capture=(path / 'capture.json').is_file(),
            trace_json_files=len(list(path.glob('timer-trace-*/*_timer.json'))),
            profiler_csvs=len(list(path.rglob('kernel_details*.csv'))))
        check = path / 'correctness.json'
        row['correctness_cases'] = len(json.loads(check.read_text())) if check.is_file() else 0
        native = path/'native-mte-correctness.json'
        row['native_mte_cases']=len(json.loads(native.read_text())) if native.is_file() else 0
        row['native_timer_json_files']=len(list((path/'native-mte-timer').glob('*_timer.json')))
        ranks.append(row)
    result = dict(receipt, exit=code, timed_out=timed_out, stop_reason=stop_reason, externally_killed=externally_killed, ranks=ranks, finished_utc=time.time(), attempt=args.attempt,run_name=run.name,deadline_epoch=args.deadline,resource_locks_used=False)
    result['status'] = 'PASS' if code == 0 and all(row['progress'] and
        row['progress']['stage'] == 'complete' and row['capture'] and row['trace_json_files'] == 3
        and row['profiler_csvs'] == 1 and row['correctness_cases'] == 5
        and row['native_mte_cases'] == 5 and row['native_timer_json_files'] == 1 for row in ranks) else 'FAIL'
    if result['status'] != 'PASS':
        lines = (run / 'torchrun.stderr').read_text(errors='replace').splitlines()
        result['error_tail'] = [line[:800] for line in lines if any(word in line for word in
            ('Error', 'error:', 'Assertion', 'Traceback', 'failed', 'Invalid_Argument'))][-5:]
        device_lines = (run / 'torchrun.stdout').read_text(errors='replace').splitlines()
        result['diagnostic_messages'] = [line[:1200] for line in device_lines if
            any(marker in line for marker in ('MegaMoE compute wait:', 'MegaMoE recv state:', 'MegaMoE recv credit:', 'MegaMoE recv progress:', 'MegaMoE recv readiness:', 'MegaMoE recv retire:'))][:48]
    (run / 'node-result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)
    if result['status'] != 'PASS':
        raise RuntimeError(json.dumps(dict(node=args.node, exit=code,
            error_tail=result.get('error_tail', [])))[:1800])


if __name__ == '__main__':
    main()
