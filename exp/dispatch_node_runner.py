"""拥有本节点 dispatch A/B 进程组，限制运行与收尾时间。"""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess

WEEKLY93_MODE = globals().get('WEEKLY93_MODE', False)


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
    cann = '/home/c00996840/pkg/cann-9.3.0' if WEEKLY93_MODE else '/home/Ascend/cann-9.2.0'
    backend_name = 'dispatch-backend-weekly93' if WEEKLY93_MODE else 'dispatch-backend'
    clock_name = 'clock-focused-weekly93-cxx17' if WEEKLY93_MODE else 'clock-focused-cxx17'
    clock_cache = 'jit-clock-pr1-weekly93-cxx17' if WEEKLY93_MODE else 'jit-clock-pr1-cxx17'
    backend_cache = 'jit-dispatch-ab-weekly93' if WEEKLY93_MODE else 'jit-dispatch-ab'
    tool = '/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13'
    libs = tool + '/lib:/home/anaconda3/envs/arc-vexa/lib:' + cann + '/lib64:/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common'
    command = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"', 'exp-dispatch-node', cann + '/set_env.sh',
               'env', 'ASCEND_HOME_PATH=' + cann, 'ASCEND_TOOLKIT_HOME=' + cann, 'LD_LIBRARY_PATH=' + libs,
               'ASCEND_OPP_PATH=' + cann + '/opp', 'ASCEND_AICPU_PATH=' + cann,
               'PYTHONPATH=' + str(root / '.exp-validation' / backend_name / 'site') + ':' + str(root / '.exp-validation' / clock_name / 'site'),
               'DG_JIT_CACHE_DIR=' + str(root / '.exp-validation' / clock_cache),
               'EP_JIT_CACHE_DIR=' + str(root / '.exp-validation' / backend_cache),
               'CPLUS_INCLUDE_PATH=' + tool + '/include',
               python, '-B', '-m', 'torch.distributed.run', '--nnodes=8', '--nproc-per-node=8',
               '--node-rank=' + str(args.node_rank), '--master-addr=' + args.master, '--master-port=' + str(args.port),
               '--max-restarts=0', str(base / 'dispatch_ab_bench.py'), '--run-id', args.run_id, '--output', str(output),
               '--warmup', '3', '--iterations', '20', '--profile-kernels']
    if WEEKLY93_MODE:
        command += ['--backend-site', str(root / '.exp-validation' / backend_name / 'site'), '--expected-runtime-root', cann]
    process = None
    def interrupted(signum, frame):
        raise InterruptedError('node_owner_signal_' + str(signum))
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        if WEEKLY93_MODE:
            inventory = dict(version=1, defaults=dict(devices=list(range(8)), probe_timeout_seconds=12),
                             environments=[dict(name='weekly93-ep64-launch-local', ssh='local')])
            probe = subprocess.run(['python3', '-B', str(base / 'check_npu_status.py'), '-'],
                input=json.dumps(inventory).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=55)
            occupancy = json.loads(probe.stdout)
            report['launch_safe_to_use'] = probe.returncode == 0 and occupancy.get('safe_to_use') is True
            assert report['launch_safe_to_use'], 'devices_not_idle_at_node_launch'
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
        report.update(error_type=type(exc).__name__, status='failed',
                      reason=str(exc)[:160] if isinstance(exc, AssertionError) else 'read_node_log')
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
