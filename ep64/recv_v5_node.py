"""Run one task-owned EP64 node in the existing runc container, in the foreground."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time


ROOT = Path('/tmp/codex-pr3-fw1-d7a9c0e-ep64-bs256-t1-20261216')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--node', type=int, choices=range(8), required=True)
    parser.add_argument('--variant', choices=('baseline', 'candidate'), required=True)
    parser.add_argument('--master-port', type=int, required=True)
    parser.add_argument('--tilexr-port', type=int, required=True)
    parser.add_argument('--worker-sha256', required=True)
    args = parser.parse_args()
    run = ROOT / ('recv-v5-' + args.variant + '01')
    assert not run.exists(), 'Run directory exists; inspect prior effects before recovery'
    distributed = json.loads((ROOT / 'recv-v5-build/runtime-distributed.json').read_text())
    assert distributed['status'] == 'PASS'
    worker = ROOT / 'recv-v5-worker.py'
    assert hashlib.sha256(worker.read_bytes()).hexdigest() == args.worker_sha256
    source = ROOT / ('DeepGEMM-Ascend-recv-v5-' + args.variant)
    cache = ROOT / 'jit-recv-v5' / args.variant
    cache.mkdir(parents=True, exist_ok=True)
    (ROOT / 'tmp').mkdir(exist_ok=True)
    (ROOT / 'torch-extensions-recv-v5').mkdir(exist_ok=True)
    reference = ROOT / 'recv-v5-reference01'
    if args.variant == 'candidate':
        for rank in range(args.node * 8, args.node * 8 + 8):
            records = json.loads((reference / f'rank{rank:04d}/complete.json').read_text())
            assert len(records) == 8 and all(row['status'] == 'PASS' for row in records)
    run.mkdir()
    environment = dict(os.environ)
    environment.update(HCCL_SOCKET_IFNAME='bond0.700', HCCL_IF_IP='7.248.102.' + str(57 + args.node),
        ASCEND_LAUNCH_BLOCKING='0', OMP_NUM_THREADS='1', MAX_JOBS='1')
    command = ['/opt/pr3/venv/bin/python3', '-m', 'torch.distributed.run', '--nnodes=8',
        '--nproc-per-node=8', '--node-rank=' + str(args.node), '--master-addr=7.248.102.57',
        '--master-port=' + str(args.master_port), str(worker), '--output', str(run),
        '--tilexr-port', str(args.tilexr_port), '--source', str(source),
        '--tilexr-source', str(ROOT / 'TileXR'), '--tilexr-install', str(ROOT / 'sdk-install'),
        '--timer', '1', '--host-compatibility-file', str(ROOT / 'recv-v5-host-compatibility.json'),
        '--variant', args.variant, '--reference-root', str(reference)]
    # env.sh has the qualified CANN/compiler paths. Override only task-owned module/cache paths afterwards.
    shell = ('source "$1"; shift; export PYTHONPATH="$1:$1/tests"; shift; '
        'export DG_JIT_CACHE_DIR="$1"; shift; exec "$@"')
    argv = ['bash', '-c', shell, 'recv-v5-node', str(ROOT / 'env.sh'), str(source), str(cache), *command]
    receipt = dict(node=args.node, variant=args.variant, pid=os.getpid(), utc=time.time(),
        worker_sha256=args.worker_sha256, npu_workload_started=True)
    (run / 'launch-started.json').write_text(json.dumps(receipt, indent=2))
    timed_out = False
    with (run / 'torchrun.stdout').open('wb') as out, (run / 'torchrun.stderr').open('wb') as err:
        process = subprocess.Popen(argv, env=environment, stdout=out, stderr=err, start_new_session=True)
        try:
            code = process.wait(timeout=1800)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=15)
            code = 124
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
        ranks.append(row)
    result = dict(receipt, exit=code, timed_out=timed_out, ranks=ranks, finished_utc=time.time())
    result['status'] = 'PASS' if code == 0 and all(row['progress'] and
        row['progress']['stage'] == 'complete' and row['capture'] and row['trace_json_files'] == 3
        and row['profiler_csvs'] == 1 and row['correctness_cases'] == 8 for row in ranks) else 'FAIL'
    if result['status'] != 'PASS':
        lines = (run / 'torchrun.stderr').read_text(errors='replace').splitlines()
        result['error_tail'] = [line[:800] for line in lines if any(word in line for word in
            ('Error', 'error:', 'Assertion', 'Traceback', 'failed', 'Invalid_Argument'))][-5:]
    (run / 'node-result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)
    if result['status'] != 'PASS':
        raise RuntimeError(json.dumps(dict(node=args.node, exit=code,
            error_tail=result.get('error_tail', [])))[:1800])


if __name__ == '__main__':
    main()
