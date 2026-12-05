"""拥有本节点 dispatch A/B 进程组，限制运行与收尾时间。"""
import argparse
import json
import os
from pathlib import Path
import signal
import re
import subprocess
import time

WEEKLY93_MODE = globals().get('WEEKLY93_MODE', False)


def wait_for_release(output, run_id, timeout=180, abort_path=None):
    deadline = time.monotonic() + timeout
    while True:
        assert not (abort_path or output / 'launch-abort.json').exists(), 'coordinated_launch_aborted'
        release = output / 'launch-release.json'
        if release.is_file():
            assert json.loads(release.read_text())['run_id'] == run_id, 'launch_release_run_mismatch'
            return
        if time.monotonic() >= deadline:
            raise TimeoutError('coordinated_launch_release_timeout')
        time.sleep(0.25)


def wait_owned_process(process, output, timeout=900, abort_path=None):
    deadline = time.monotonic() + timeout
    while True:
        assert not (abort_path or output / 'launch-abort.json').exists(), 'peer_failed_abort_owned_process'
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired('owned_torchrun', timeout)
        try:
            return process.wait(timeout=min(1, remaining))
        except subprocess.TimeoutExpired:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node-rank', type=int, required=True)
    parser.add_argument('--master', required=True)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--base', type=Path, required=True, help='本轮已校验的隔离脚本目录，无默认值')
    parser.add_argument('--coordinated-start', action='store_true', help='等待全部参与节点统一放行，节点失败时协同收尾；默认关闭')
    parser.add_argument('--rendezvous-timeout', type=int, default=60, help='周版本 torchrun rendezvous 超时秒数，默认 60')
    parser.add_argument('--collective-only', action='store_true', help='只执行纯 Torch HCCL 基础诊断，不导入 clock/DeepEP；默认关闭')
    parser.add_argument('--business-ep16', action='store_true', help='显式执行两机业务 smoke，每组预热 1 次、采样 2 次；默认关闭')
    parser.add_argument('--business-ep32', action='store_true', help='显式执行四机业务 smoke，每组预热 1 次、采样 2 次；默认关闭')
    parser.add_argument('--hccl-npu-socket-port-range', help='显式设置本轮 HCCL NPU 端口范围，如 31000-31127；默认不覆盖')
    parser.add_argument('--execution-timeout', type=int, default=900, help='本节点 worker 执行上限秒数，默认 900；诊断用例显式设为 240')
    parser.add_argument('--nnodes', type=int, default=8, choices=(2, 4, 8), help='参与节点数，默认 8；两机或四机要求显式选择对应诊断')
    args = parser.parse_args()
    assert 0 <= args.node_rank < args.nnodes and args.run_id.replace('-', '').replace('_', '').isalnum()
    assert args.collective_only or args.nnodes == 8 or args.business_ep16 or args.business_ep32
    assert not args.business_ep16 or (WEEKLY93_MODE and args.nnodes == 2 and not args.collective_only)
    assert not args.business_ep32 or (WEEKLY93_MODE and args.nnodes == 4 and not args.collective_only and not args.business_ep16)
    assert args.rendezvous_timeout > 0
    assert args.execution_timeout > 0
    if args.hccl_npu_socket_port_range is not None:
        assert WEEKLY93_MODE and re.fullmatch(r'[0-9]+-[0-9]+', args.hccl_npu_socket_port_range)
        low, high = map(int, args.hccl_npu_socket_port_range.split('-'))
        assert 1024 <= low <= high <= 65535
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
    business_smoke = args.business_ep16 or args.business_ep32
    tool = '/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13'
    libs = tool + '/lib:/home/anaconda3/envs/arc-vexa/lib:' + cann + '/lib64:/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common'
    command = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"', 'exp-dispatch-node', cann + '/set_env.sh',
               'env', 'ASCEND_HOME_PATH=' + cann, 'ASCEND_TOOLKIT_HOME=' + cann, 'LD_LIBRARY_PATH=' + libs,
               'ASCEND_OPP_PATH=' + cann + '/opp', 'ASCEND_AICPU_PATH=' + cann,
               'PYTHONPATH=' + str(root / '.exp-validation' / backend_name / 'site') + ':' + str(root / '.exp-validation' / clock_name / 'site'),
               'DG_JIT_CACHE_DIR=' + str(root / '.exp-validation' / clock_cache),
               'EP_JIT_CACHE_DIR=' + str(root / '.exp-validation' / backend_cache),
               'CPLUS_INCLUDE_PATH=' + tool + '/include',
               python, '-B', '-m', 'torch.distributed.run', '--nnodes=' + str(args.nnodes), '--nproc-per-node=8',
               '--node-rank=' + str(args.node_rank), '--master-addr=' + args.master, '--master-port=' + str(args.port),
               '--max-restarts=0', str(base / 'dispatch_ab_bench.py'), '--run-id', args.run_id, '--output', str(output),
               '--warmup', '1' if business_smoke else '3', '--iterations', '2' if business_smoke else '20', '--profile-kernels']
    if args.business_ep16:
        command += ['--allow-ep16']
    if args.business_ep32:
        command += ['--allow-ep32']
    if args.hccl_npu_socket_port_range is not None:
        command.insert(command.index(python), 'HCCL_NPU_SOCKET_PORT_RANGE=' + args.hccl_npu_socket_port_range)
        report['hccl_npu_socket_port_range'] = args.hccl_npu_socket_port_range
    if WEEKLY93_MODE:
        command.insert(command.index('--max-restarts=0'), '--rdzv-conf=timeout=' + str(args.rendezvous_timeout))
        command += ['--backend-site', str(root / '.exp-validation' / backend_name / 'site'), '--expected-runtime-root', cann]
    if args.collective_only:
        assert WEEKLY93_MODE
        index = command.index(str(base / 'dispatch_ab_bench.py'))
        command = command[:index] + [str(base / 'collective_worker.py'), '--output', str(output),
            '--expected-world', str(args.nnodes * 8), '--payload-bytes', '2304', '--expected-runtime-root', cann]
        command = ['PYTHONPATH=' if value.startswith('PYTHONPATH=') else value for value in command]
    process = None
    def interrupted(signum, frame):
        raise InterruptedError('node_owner_signal_' + str(signum))
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    def checkpoint_owner():
        temporary = output / 'node-owner.tmp'
        temporary.write_text(json.dumps(report), encoding='utf-8')
        temporary.replace(output / 'node-owner.json')
    def require_idle():
        inventory = dict(version=1, defaults=dict(devices=list(range(8)), probe_timeout_seconds=12),
                         environments=[dict(name='weekly93-ep64-launch-local', ssh='local')])
        probe = subprocess.run(['python3', '-B', str(base / 'check_npu_status.py'), '-'],
            input=json.dumps(inventory).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=55)
        occupancy = json.loads(probe.stdout)
        report['launch_safe_to_use'] = probe.returncode == 0 and occupancy.get('safe_to_use') is True
        assert report['launch_safe_to_use'], 'devices_not_idle_at_node_launch'
    try:
        if args.coordinated_start:
            assert not (base / 'launch-abort.json').exists(), 'coordinated_launch_aborted'
        if WEEKLY93_MODE:
            require_idle()
        if args.coordinated_start:
            report.update(status='ready', stage='waiting_cluster_release', owner_pid=os.getpid())
            checkpoint_owner()
            wait_for_release(output, args.run_id, abort_path=base / 'launch-abort.json')
            if WEEKLY93_MODE:
                require_idle()
        with (output / 'torchrun.log').open('xb') as log:
            process = subprocess.Popen(command, stdout=log, stderr=log, start_new_session=True, cwd=base)
            report.update(torchrun_pid=process.pid, status='running', stage='torchrun')
            checkpoint_owner()
            try:
                code = wait_owned_process(process, output, timeout=args.execution_timeout, abort_path=base / 'launch-abort.json') if args.coordinated_start else process.wait(timeout=args.execution_timeout)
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
