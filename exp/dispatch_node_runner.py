"""拥有本节点 dispatch A/B 进程组，限制运行与收尾时间。"""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node-rank', type=int, required=True)
    parser.add_argument('--master', required=True)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--base', type=Path, required=True, help='本轮已校验的隔离脚本目录，无默认值')
    args = parser.parse_args()
    assert 0 <= args.node_rank < 8 and args.run_id.replace('-', '').replace('_', '').isalnum()
    root = Path('/home/c00996840/ai/exp')
    base = args.base
    assert base.parent == root / '.exp-validation' and base.name == args.run_id
    output = root / 'run' / args.run_id
    output.mkdir(parents=True, exist_ok=False)
    report = dict(status='failed', node_rank=args.node_rank, run_id=args.run_id, output=str(output), forced_kill=False)
    python = '/home/anaconda3/envs/arc-vexa/bin/python'
    cann = '/home/Ascend/cann-9.2.0'
    tool = '/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13'
    libs = tool + '/lib:/home/anaconda3/envs/arc-vexa/lib:' + cann + '/lib64:/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common'
    command = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"', 'exp-dispatch-node', cann + '/set_env.sh',
               'env', 'ASCEND_HOME_PATH=' + cann, 'ASCEND_TOOLKIT_HOME=' + cann, 'LD_LIBRARY_PATH=' + libs,
               'PYTHONPATH=' + str(root / '.exp-validation/dispatch-backend/site') + ':' + str(root / '.exp-validation/clock-focused-cxx17/site'),
               'DG_JIT_CACHE_DIR=' + str(root / '.exp-validation/jit-clock-pr1-cxx17'),
               'EP_JIT_CACHE_DIR=' + str(root / '.exp-validation/jit-dispatch-ab'),
               'CPLUS_INCLUDE_PATH=' + tool + '/include',
               python, '-B', '-m', 'torch.distributed.run', '--nnodes=8', '--nproc-per-node=8',
               '--node-rank=' + str(args.node_rank), '--master-addr=' + args.master, '--master-port=' + str(args.port),
               '--max-restarts=0', str(base / 'dispatch_ab_bench.py'), '--run-id', args.run_id, '--output', str(output),
               '--warmup', '3', '--iterations', '20', '--profile-kernels']
    process = None
    def interrupted(signum, frame):
        raise InterruptedError('node_owner_signal_' + str(signum))
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        with (output / 'torchrun.log').open('xb') as log:
            process = subprocess.Popen(command, stdout=log, stderr=log, start_new_session=True, cwd=base)
            report['torchrun_pid'] = process.pid
            (output / 'node-owner.json').write_text(json.dumps(report), encoding='utf-8')
            try:
                code = process.wait(timeout=900)
            except subprocess.TimeoutExpired:
                report['timed_out'] = True
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    code = process.wait(timeout=45)
                except subprocess.TimeoutExpired:
                    report['forced_kill'] = True
                    os.killpg(process.pid, signal.SIGKILL)
                    code = process.wait(timeout=15)
            report['torchrun_exit_code'] = code
            report['status'] = 'passed' if code == 0 and not report.get('timed_out') else 'failed'
    except BaseException as exc:
        report.update(error_type=type(exc).__name__, status='failed')
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=45)
            except subprocess.TimeoutExpired:
                report['forced_kill'] = True
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=15)
    (output / 'node-result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
