"""180 单机八卡验证隔离后端、时钟接入和逐任务 profiler 采集。"""
import datetime
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
WEEKLY93_MODE = globals().get('WEEKLY93_MODE', False)
RESUME_WEEKLY = globals().get('RESUME_WEEKLY93_SMOKE', False)
CANN93_MODE = globals().get('CANN93_MODE', False)
MIXED_RUNTIME = globals().get('CANN93_BUILD_CANN92_RUNTIME', False)
PRELOAD_OPAPI = globals().get('HYBRID_PRELOAD_OPAPI', False)
RESUME_PRELOAD = globals().get('RESUME_HYBRID_PRELOAD', False)
HYBRID_TOOLKIT = globals().get('HYBRID_TOOLKIT', False)
assert not MIXED_RUNTIME or CANN93_MODE
assert not PRELOAD_OPAPI or MIXED_RUNTIME
assert not RESUME_PRELOAD or PRELOAD_OPAPI
assert not HYBRID_TOOLKIT or (PRELOAD_OPAPI and not RESUME_PRELOAD)
assert not WEEKLY93_MODE or not (CANN93_MODE or MIXED_RUNTIME or PRELOAD_OPAPI or RESUME_PRELOAD or HYBRID_TOOLKIT)
assert not RESUME_WEEKLY or WEEKLY93_MODE
BASE_NAME = 'dispatch-ab-cann93-cann92-runtime' if MIXED_RUNTIME else ('dispatch-ab-cann93' if CANN93_MODE else 'dispatch-ab')
if PRELOAD_OPAPI:
    BASE_NAME += '-preload'
if HYBRID_TOOLKIT:
    BASE_NAME += '-toolkit'
BASE = ROOT / '.exp-validation' / BASE_NAME
CANN = '/mnt/share/chenxu/cann-9.3.0' if CANN93_MODE else '/home/Ascend/cann-9.2.0'
RUNTIME = '/home/Ascend/cann-9.2.0' if MIXED_RUNTIME else CANN
BACKEND = ROOT / ('.exp-validation/dispatch-backend-cann93' if CANN93_MODE else '.exp-validation/dispatch-backend')
CLOCK = ROOT / ('.exp-validation/clock-focused-cann93-cxx17' if CANN93_MODE else '.exp-validation/clock-focused-cxx17')
if WEEKLY93_MODE:
    BASE = ROOT / '.exp-validation/dispatch-ab-weekly93'
    CANN = RUNTIME = '/home/c00996840/pkg/cann-9.3.0'
    BACKEND = ROOT / '.exp-validation/dispatch-backend-weekly93'
    CLOCK = ROOT / '.exp-validation/clock-focused-weekly93-cxx17'
TOOL = '/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13'
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'


def main():
    receipt_name = 'dispatch-ab-smoke8-cann93-cann92-runtime-result.json' if MIXED_RUNTIME else ('dispatch-ab-smoke8-cann93-result.json' if CANN93_MODE else 'dispatch-ab-smoke8-result.json')
    if PRELOAD_OPAPI:
        receipt_name = receipt_name.replace('-result.json', '-preload-result.json')
    if HYBRID_TOOLKIT:
        receipt_name = receipt_name.replace('-result.json', '-toolkit-result.json')
    if WEEKLY93_MODE:
        receipt_name = 'dispatch-ab-smoke8-weekly93-result.json'
    receipt = ROOT / 'run/scripts' / receipt_name
    prior = None
    if RESUME_WEEKLY:
        prior = json.loads(receipt.read_text())
        assert prior['status'] == 'failed' and prior['failed_stage'] == 'final_launch_occupancy'
        assert prior['reason'] == 'devices_not_idle_at_smoke_launch'
        assert prior['tests_started'] is False and prior['npu_tests_run'] is False and 'torchrun_pid' not in prior
        assert prior['single_device_jit_compile_load_passed'] is True
        assert prior['runtime_cann_root'] == prior['cann_root'] == CANN and not prior['mixed_build_runtime']
    elif RESUME_PRELOAD:
        prior = json.loads(receipt.read_text())
        assert prior['status'] == 'failed'
        assert (prior['failed_stage'], prior['reason']) in (
            ('single_device_jit_compile_load', 'devices_not_idle_after_jit'),
            ('final_launch_occupancy', 'devices_not_idle_at_smoke_launch'))
        assert prior['tests_started'] is False and prior['npu_tests_run'] is False and 'torchrun_pid' not in prior
        assert prior['single_device_jit_compile_load_passed'] is True and prior['preload_opapi'] is True
        assert prior['runtime_cann_root'] == RUNTIME and prior['cann_root'] == CANN
    else:
        assert not receipt.exists() and not BASE.exists(), 'prior_smoke_requires_inspection'
    backend = json.loads((BACKEND / 'manifest.json').read_text())
    assert backend['status'] == 'passed' and backend['device_sources_unchanged']
    native = next((Path(backend['target']) / 'deep_ep').glob('_C.*.so'))
    assert hashlib.sha256(native.read_bytes()).hexdigest() == backend['binary_sha256']
    clock = json.loads((CLOCK / 'manifest.json').read_text())
    assert clock['status'] == 'passed'
    if WEEKLY93_MODE:
        built = json.loads((ROOT / 'run/scripts/weekly93-build-result.json').read_text())
        assert built['status'] == 'passed' and built['cann_root'] == CANN
        assert clock['cann_root'] == backend['cann_root'] == CANN
        assert hashlib.sha256(Path(clock['binary']).read_bytes()).hexdigest() == clock['binary_sha256']
        assert clock['binary_sha256'] == built['clock']['binary_sha256'] == '3854f42483d1a05ba8f11af5378af52ed4863ca91a68593e13cc2a5197c17b25'
        assert backend['binary_sha256'] == built['backend']['binary_sha256'] == '7d06b6240eca432f52ac3a4a6c345e7ab762d4d7de7a36b0710b70f53097d748'
        assert hashlib.sha256((Path(CANN) / 'lib64/libhcomm.so').read_bytes()).hexdigest() == '4d0e1ab682caf161d62d86ca59bcb59161c50397b21b29fe5868a841694bea50'
    elif CANN93_MODE:
        assert clock['cann_root'] == backend['cann_root'] == CANN
        assert hashlib.sha256(Path(clock['binary']).read_bytes()).hexdigest() == clock['binary_sha256']
        assert hashlib.sha256((Path(CANN) / 'lib64/libhcomm.so').read_bytes()).hexdigest() == 'fcbf0e8e60d60e11fc458a26c21568583ad2730f4cf8b706079afbde590a379a'
    else:
        assert clock['single_device_jit_compile_load_passed']
    if MIXED_RUNTIME:
        previous = json.loads((ROOT / 'run/scripts/cann93-collective-probe-result.json').read_text())
        assert previous['inspection_complete'] and previous['all_two_devices_idle_after']
        assert [row['collective_passed'] for row in previous['probe_results']] == [False, True]
        assert hashlib.sha256((Path(RUNTIME) / 'lib64/libhcomm.so').read_bytes()).hexdigest() == 'a84d76e3d408cfcdbff2662823cd3b049b7ea638eb8ed421f22f052efb46d6c8'
    if PRELOAD_OPAPI:
        previous = json.loads((ROOT / 'run/scripts/dispatch-ab-smoke8-cann93-cann92-runtime-result.json').read_text())
        assert previous['status'] == 'failed' and previous['rank_stages'] == ['import']
        assert previous['npu_tests_run'] is False and previous['all_8_devices_idle_after']
        assert 'unexpected_runtime_library_path' in previous['error_excerpt'][0]
    if HYBRID_TOOLKIT:
        previous = json.loads((ROOT / 'run/scripts/dispatch-ab-smoke8-cann93-cann92-runtime-preload-result.json').read_text())
        assert previous['status'] == 'failed' and previous['failed_stage'] == 'collect_smoke'
        assert previous['all_8_devices_idle_after'] and previous['npu_tests_run'] is False
    if not (RESUME_PRELOAD or RESUME_WEEKLY):
        BASE.mkdir()
    for name, source in [('dispatch_ab_bench.py', WORKER_SOURCE), ('dispatch_profile.py', PROFILE_SOURCE),
                         ('check_npu_status.py', STATUS_SOURCE)]:
        if RESUME_PRELOAD or RESUME_WEEKLY:
            assert (BASE / name).read_text(encoding='utf-8') == source, 'deployed_source_changed_before_resume'
        else:
            (BASE / name).write_text(source, encoding='utf-8')
    run_prefix = 'dispatch-ab-smoke8-cann93-cann92rt-' if MIXED_RUNTIME else ('dispatch-ab-smoke8-cann93-' if CANN93_MODE else 'dispatch-ab-smoke8-')
    if WEEKLY93_MODE:
        run_prefix = 'dispatch-ab-smoke8-weekly93-'
    if PRELOAD_OPAPI:
        run_prefix += 'preload-'
    if HYBRID_TOOLKIT:
        run_prefix += 'toolkit-'
    run_id = run_prefix + datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    output = ROOT / 'run' / run_id
    output.mkdir()
    report = dict(status='failed', phase='dispatch_ab_smoke8', run_id=run_id, output=str(output),
                  tests_started=False, npu_tests_run=False, scope='smoke_only_not_ep64_performance',
                  context=dict(ep=8, total_bs=32, tokens_per_rank=4, experts=48, local_experts=6,
                               hidden=5120, topk=6, dtype='bfloat16', warmup=1, iterations=2,
                               expert_alignment=256, lead_us=200000),
                  backend_binary_sha256=backend['binary_sha256'], backend_patch_sha256=backend['patch_sha256'],
                  clock_binary_sha256=clock['binary_sha256'], cann_root=CANN, runtime_cann_root=RUNTIME,
                  mixed_build_runtime=MIXED_RUNTIME, preload_opapi=PRELOAD_OPAPI)
    if RESUME_PRELOAD or RESUME_WEEKLY:
        assert prior['context'] == report['context']
        assert prior['backend_binary_sha256'] == report['backend_binary_sha256']
        assert prior['clock_binary_sha256'] == report['clock_binary_sha256']
        (output / 'previous-attempt.json').write_bytes(receipt.read_bytes())
        jit_log = Path(prior.get('jit_reused_from', str(Path(prior['output']) / 'single-device-jit.log')))
        assert jit_log.is_file() and jit_log.is_relative_to(ROOT / 'run'), 'prior_jit_log_missing'
        with jit_log.open('rb') as stream:
            stream.seek(max(0, jit_log.stat().st_size - 4096))
            assert b'jit_load_passed' in stream.read(), 'prior_jit_pass_marker_missing'
        report.update(resumed_from=prior['run_id'], single_device_jit_compile_load_passed=True,
                      jit_reused_from=str(jit_log))
    stage = 'preflight_occupancy'
    def checkpoint():
        receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')
    def occupancy(wait):
        inventory = dict(version=1, defaults=dict(devices=list(range(8)), probe_timeout_seconds=12),
                         environments=[dict(name='dispatch-smoke-local', ssh='local')])
        p = subprocess.run(['python3', '-B', str(BASE / 'check_npu_status.py'), '-', '--wait-timeout', str(wait), '--interval', '5'],
            input=json.dumps(inventory).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=wait + 60)
        data = json.loads(p.stdout)
        return dict(exit_code=p.returncode, safe_to_use=p.returncode == 0 and data.get('safe_to_use') is True,
                    devices=[dict(id=d['id'], state=d['state']) for e in data['environments'] for d in e['devices']])
    def occupant(device):
        p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12)
        pids = sorted({int(value) for value in re.findall(r'Process id\s*:\s*(\d+)', p.stdout.decode(errors='replace'))})
        rows = []
        for pid in pids[:16]:
            proc = Path('/proc') / str(pid)
            row = dict(pid=pid, host_process_present=proc.exists(), belongs_to_this_test=None)
            try:
                command = (proc / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
                row.update(process_name=(proc / 'comm').read_text().strip()[:60],
                    belongs_to_this_test=str(BASE) in command or (proc / 'cwd').resolve() == BASE)
            except OSError:
                pass
            rows.append(row)
        return dict(device=device, query_exit_code=p.returncode, processes=rows)
    try:
        jit_home = CANN
        if HYBRID_TOOLKIT:
            stage = 'create_private_toolkit_paths'
            report['hybrid_toolkit'] = create_hybrid_toolkit(
                ROOT / '.exp-validation/toolkit-cann93-compiler-cann92-runtime', CANN, RUNTIME)
            jit_home = report['hybrid_toolkit']['toolkit_home']
            assert report['hybrid_toolkit']['compiler_sha256'] == 'd18a84e77e4d6c2c64d4fe4a5efdd58a3239b9a05c6e30aef086ee3b20fb7cb0'
            assert report['hybrid_toolkit']['hcomm_sha256'] == 'a84d76e3d408cfcdbff2662823cd3b049b7ea638eb8ed421f22f052efb46d6c8'
        if RESUME_PRELOAD or RESUME_WEEKLY or HYBRID_TOOLKIT:
            stage = 'inspect_device_occupants_before_wait'
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                report['occupants_before_wait'] = list(pool.map(occupant, range(8)))
            checkpoint()
            assert not any(p.get('belongs_to_this_test') is True for d in report['occupants_before_wait'] for p in d['processes']), 'unexpected_prior_owned_process_requires_inspection'
        stage = 'preflight_occupancy'
        report['preflight'] = occupancy(0 if RESUME_PRELOAD or RESUME_WEEKLY or HYBRID_TOOLKIT else 120)
        checkpoint()
        if not (RESUME_PRELOAD or RESUME_WEEKLY or HYBRID_TOOLKIT):
            assert report['preflight']['safe_to_use'], 'devices_busy_or_unknown_no_test_started'
        port = 29792 if WEEKLY93_MODE else (29789 if HYBRID_TOOLKIT else (29788 if PRELOAD_OPAPI else (29787 if MIXED_RUNTIME else (29783 if CANN93_MODE else 29781))))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', port))
        libs = TOOL + '/lib:/home/anaconda3/envs/arc-vexa/lib:' + RUNTIME + '/lib64:/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common'
        site = str(BACKEND / 'site') + ':' + str(CLOCK / 'site')
        clock_cache = ROOT / ('.exp-validation/jit-clock-pr1-cann93-cxx17' if CANN93_MODE else '.exp-validation/jit-clock-pr1-cxx17')
        backend_cache = ROOT / ('.exp-validation/jit-dispatch-ab-cann93' if CANN93_MODE else '.exp-validation/jit-dispatch-ab')
        if WEEKLY93_MODE:
            clock_cache = ROOT / '.exp-validation/jit-clock-pr1-weekly93-cxx17'
            backend_cache = ROOT / '.exp-validation/jit-dispatch-ab-weekly93'
        if MIXED_RUNTIME:
            clock_cache = ROOT / '.exp-validation/jit-clock-pr1-cann93-cann92rt'
            backend_cache = ROOT / '.exp-validation/jit-dispatch-ab-cann93-cann92rt'
        if HYBRID_TOOLKIT:
            clock_cache = ROOT / '.exp-validation/jit-clock-pr1-cann93-cann92rt-toolkit'
            backend_cache = ROOT / '.exp-validation/jit-dispatch-ab-cann93-cann92rt-toolkit'
        command = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"', 'dispatch-smoke', RUNTIME + '/set_env.sh',
            'env', 'ASCEND_HOME_PATH=' + jit_home, 'ASCEND_TOOLKIT_HOME=' + RUNTIME, 'LD_LIBRARY_PATH=' + libs,
            'ASCEND_OPP_PATH=' + RUNTIME + '/opp', 'ASCEND_AICPU_PATH=' + RUNTIME,
            'PYTHONPATH=' + site, 'CPLUS_INCLUDE_PATH=' + TOOL + '/include',
            'EP_JIT_CACHE_DIR=' + str(backend_cache), 'DG_JIT_CACHE_DIR=' + str(clock_cache),
            PYTHON, '-B', '-m', 'torch.distributed.run', '--nnodes=1', '--nproc-per-node=8',
            '--node-rank=0', '--master-addr=127.0.0.1', '--master-port=' + str(port), '--max-restarts=0',
            str(BASE / 'dispatch_ab_bench.py'), '--run-id', run_id, '--output', str(output),
            '--warmup', '1', '--iterations', '2', '--profile-kernels', '--backend-site', str(BACKEND / 'site')]
        if MIXED_RUNTIME or WEEKLY93_MODE:
            command += ['--expected-runtime-root', RUNTIME]
        if PRELOAD_OPAPI:
            command += ['--preload-opapi']
            stage = 'verify_runtime_import_before_device_initialization'
            index = command.index(PYTHON)
            probe_code = ('import ctypes,json,pathlib,torch,torch_npu; '
                'opapi=ctypes.CDLL(' + repr(RUNTIME + '/lib64/libopapi.so') + ',mode=ctypes.RTLD_GLOBAL); '
                'import deep_ep,exp_clock_pr1; from dispatch_ab_bench import loaded_runtime_libraries; '
                'print(json.dumps(loaded_runtime_libraries(pathlib.Path(' + repr(RUNTIME) + '))))')
            with (output / 'runtime-import-preflight.log').open('xb') as log:
                probe = subprocess.run(command[:index] + [PYTHON, '-B', '-c', probe_code],
                    stdout=subprocess.PIPE, stderr=log, cwd=BASE, timeout=90)
                log.write(probe.stdout)
            assert probe.returncode == 0, 'runtime_import_preflight_failed'
            report['loaded_runtime_libraries_before_jit'] = json.loads(probe.stdout)
        if (CANN93_MODE or WEEKLY93_MODE) and not (RESUME_PRELOAD or RESUME_WEEKLY or HYBRID_TOOLKIT):
            stage = 'single_device_jit_compile_load'
            # 复用同一套命令内环境；只进行编译加载，不启动时钟设备 kernel。
            index = command.index(PYTHON)
            jit_command = command[:index] + [PYTHON, '-B', '-c',
                'import torch,torch_npu; '
                + ('import ctypes; opapi=ctypes.CDLL(' + repr(RUNTIME + '/lib64/libopapi.so') + ',mode=ctypes.RTLD_GLOBAL); ' if PRELOAD_OPAPI else '')
                + 'from exp_clock_pr1 import _C; '
                'torch.npu.set_device(0); _C._clock_benchmark_device_cxx17(); '
                '_C._clock_align_warmup(); torch.npu.synchronize(); torch.npu.empty_cache(); print("jit_load_passed")']
            report['jit_device_initialization_performed'] = True
            checkpoint()
            with (output / 'single-device-jit.log').open('xb') as log:
                process = subprocess.Popen(jit_command, stdout=log, stderr=log, cwd=BASE, start_new_session=True)
                try:
                    code = process.wait(timeout=180)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        report['forced_kill'] = True
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait(timeout=10)
                    raise
            assert code == 0, 'single_device_jit_compile_load_failed'
            report['single_device_jit_compile_load_passed'] = True
            report['after_jit_occupancy'] = occupancy(0)
            assert report['after_jit_occupancy']['safe_to_use'], 'devices_not_idle_after_jit'
        stage = 'final_launch_occupancy'
        report['launch_occupancy'] = occupancy(120 if RESUME_PRELOAD or RESUME_WEEKLY or HYBRID_TOOLKIT else 0)
        assert report['launch_occupancy']['safe_to_use'], 'devices_not_idle_at_smoke_launch'
        stage = 'run_smoke'
        with (output / 'torchrun.log').open('xb') as log:
            process = subprocess.Popen(command, stdout=log, stderr=log, cwd=BASE, start_new_session=True)
            report.update(tests_started=True, npu_tests_run=None, torchrun_pid=process.pid)
            checkpoint()
            try:
                code = process.wait(timeout=660)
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
        stage = 'collect_smoke'
        ranks = [json.loads(path.read_text()) for path in output.glob('rank-*.json')]
        report.update(ranks_reported=len(ranks), ranks_passed=sum(r['status'] == 'passed' for r in ranks),
                      correctness_passed=sum(r['correctness_passed'] for r in ranks),
                      cleanup_completed=sum(r.get('cleanup_completed') is True for r in ranks),
                      npu_tests_run=any(r['samples'] for r in ranks),
                      rank_stages=sorted({r['stage'] for r in ranks}),
                      error_excerpt=list(dict.fromkeys(r['error'][:350] for r in ranks if r.get('error')))[:3])
        assert code == 0 and not report.get('timed_out'), 'smoke_torchrun_failed'
        assert len(ranks) == 8 and {r['rank'] for r in ranks} == set(range(8)), 'incomplete_smoke_ranks'
        assert report['ranks_passed'] == report['correctness_passed'] == report['cleanup_completed'] == 8
        if MIXED_RUNTIME or WEEKLY93_MODE:
            maps = [r['loaded_runtime_libraries_after_test'] for r in sorted(ranks, key=lambda r:r['rank'])]
            assert all(row == maps[0] for row in maps), 'rank_runtime_library_mismatch'
            report['loaded_runtime_libraries'] = maps[0]
        assert all(sum(s['phase'] == 'measured' and 'kernel_profile' in s for s in r['samples']) == 4 for r in ranks), 'kernel_samples_incomplete'
        report.update(status='passed', profiled_pair_samples=32)
    except Exception as exc:
        report.update(status='failed', failed_stage=stage, error_type=type(exc).__name__,
                      reason=str(exc)[:180] if isinstance(exc, AssertionError) else 'read_saved_smoke_log')
        errors = []
        for name in ('runtime-import-preflight.log', 'single-device-jit.log', 'torchrun.log'):
            path = output / name
            if path.is_file():
                errors.extend(line[:300] for line in path.read_text(errors='replace').splitlines()
                    if re.search(r'Error|Exception|error:|failed|undefined|not found', line)
                    and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I))
        report['error_excerpt'] = list(dict.fromkeys(errors[:2] + errors[-2:]))
    finally:
        if report['tests_started'] or report.get('jit_device_initialization_performed'):
            try:
                report['postflight'] = occupancy(0)
                report['all_8_devices_idle_after'] = report['postflight']['safe_to_use']
                if not report['all_8_devices_idle_after']:
                    report['status'] = 'failed'
            except Exception as exc:
                report.update(status='failed', postflight_error=type(exc).__name__)
        checkpoint()
    if report['status'] == 'passed':
        exported = report
    else:
        exported = {key: report[key] for key in ('status', 'phase', 'run_id', 'output', 'failed_stage',
            'reason', 'error_type', 'tests_started', 'npu_tests_run', 'ranks_reported', 'ranks_passed',
            'correctness_passed', 'cleanup_completed', 'rank_stages', 'all_8_devices_idle_after',
            'single_device_jit_compile_load_passed', 'resumed_from') if key in report}
        exported['error_excerpt'] = [line[:250] for line in report.get('error_excerpt', [])[:2]]
        for key in ('preflight', 'launch_occupancy', 'postflight'):
            if key in report:
                exported[key] = dict(safe_to_use=report[key]['safe_to_use'],
                    nonidle_devices=[d['id'] for d in report[key]['devices'] if d['state'] != 'idle'])
        owners = report.get('occupants_before_wait', [])
        exported['occupants_before_wait'] = dict(
            process_count=len({p['pid'] for d in owners for p in d['processes']}),
            process_names=sorted({p.get('process_name', 'unavailable') for d in owners for p in d['processes']}),
            owned_pids=sorted({p['pid'] for d in owners for p in d['processes'] if p.get('belongs_to_this_test') is True}))
    print(json.dumps(exported))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
