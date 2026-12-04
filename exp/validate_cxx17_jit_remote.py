"""选用 180 上已确认空闲的一张授权卡，验证已构建时钟 JIT 的编译加载。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time

ROOT = Path('/home/c00996840/ai/exp')
BASE = ROOT / '.exp-validation/clock-focused-cxx17'
CANN = '/home/Ascend/cann-9.2.0'
TOOL = '/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13'
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'


def main():
    folder = ROOT / 'run/scripts'
    receipt = folder / 'clock-cxx17-jit-validation.json'
    assert not receipt.exists(), 'prior_jit_validation_inspect_first'
    previous = json.loads((folder / 'pr1-clock-focused-cxx17-build-result.json').read_text())
    assert previous['status'] == 'failed' and previous['failed_stage'] == 'single_device_jit_compile_load'
    assert previous['reason'] == 'device0_not_confirmed_idle'
    assert previous['focused_build_passed'] and previous['focused_import_passed']
    assert not previous.get('jit_device_initialization_performed')
    assert hashlib.sha256(Path(previous['binary']).read_bytes()).hexdigest() == previous['binary_sha256']
    assert not (BASE / 'manifest.json').exists()
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    log_path = folder / ('clock-cxx17-jit-validation-' + stamp + '.log')
    result = dict(status='failed', phase='clock_cxx17_single_device_jit_validation',
                  npu_tests_run=False, device_kernels_launched=False, log=str(log_path))
    stage = 'select_idle_device'
    with log_path.open('xb') as log:
        def occupancy(devices):
            inventory = dict(version=1, defaults=dict(devices=devices, probe_timeout_seconds=12),
                             environments=[dict(name='clock-jit-local', ssh='local')])
            p = subprocess.run(['python3', '-B', '-c', STATUS_SOURCE, '-'], input=json.dumps(inventory).encode(),
                               stdout=subprocess.PIPE, stderr=log, timeout=60)
            log.write(p.stdout)
            return p.returncode, json.loads(p.stdout)
        try:
            deadline = time.monotonic() + 120
            while True:
                _, data = occupancy(list(range(8)))
                devices = [dict(id=d['id'], state=d['state']) for e in data['environments'] for d in e['devices']]
                idle = [d['id'] for d in devices if d['state'] == 'idle']
                result['observed_devices'] = devices
                if idle:
                    selected = idle[0]
                    break
                assert time.monotonic() < deadline, 'no_authorized_device_confirmed_idle'
                time.sleep(5)
            code, before = occupancy([selected])
            assert code == 0 and before.get('safe_to_use') is True, 'selected_device_not_idle_at_launch'
            result.update(device=selected, selected_device_idle_before=True)
            stage = 'jit_compile_and_load'
            libraries = TOOL + '/lib:/home/anaconda3/envs/arc-vexa/lib:' + CANN + '/lib64:/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common'
            command = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"',
                'exp-clock-jit', CANN + '/set_env.sh', 'env', 'ASCEND_HOME_PATH=' + CANN, 'ASCEND_TOOLKIT_HOME=' + CANN,
                'LD_LIBRARY_PATH=' + libraries, 'PYTHONPATH=' + str(BASE / 'site'),
                'DG_JIT_CACHE_DIR=' + str(ROOT / '.exp-validation/jit-clock-pr1-cxx17'),
                PYTHON, '-B', '-c',
                'import sys,torch,torch_npu; from exp_clock_pr1 import _C; '
                'torch.npu.set_device(int(sys.argv[1])); _C._clock_benchmark_device_cxx17(); '
                '_C._clock_align_warmup(); torch.npu.synchronize(); torch.npu.empty_cache(); '
                'print("CLOCK_JIT_CXX17_COMPILE_LOAD_PASSED")', str(selected)]
            p = subprocess.Popen(command, cwd=BASE, stdout=log, stderr=log, start_new_session=True)
            result['jit_device_initialization_performed'] = True
            try:
                try:
                    code = p.wait(timeout=180)
                except subprocess.TimeoutExpired:
                    result['timed_out'] = True
                    os.killpg(p.pid, signal.SIGTERM)
                    try:
                        p.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        result['forced_kill'] = True
                        os.killpg(p.pid, signal.SIGKILL)
                        p.wait(timeout=10)
                    raise
                result['compile_load_exit_code'] = code
                assert code == 0, 'jit_compile_load_failed_read_saved_log'
            finally:
                code, after = occupancy([selected])
                result['selected_device_idle_after'] = code == 0 and after.get('safe_to_use') is True
            assert result['selected_device_idle_after'], 'post_jit_occupancy_not_idle'
            result.update(status='passed', single_device_jit_compile_load_passed=True,
                          binary_sha256=previous['binary_sha256'], device_cxx_standard='c++17')
            manifest = dict(previous)
            for key in ('failed_stage', 'error_type', 'reason', 'error_excerpt'):
                manifest.pop(key, None)
            manifest.update(status='passed', single_device_jit_compile_load_passed=True,
                            jit_validation=dict(result), initial_attempt_status='blocked_before_device_initialization')
            (BASE / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        except Exception as exc:
            result.update(status='failed', failed_stage=stage, error_type=type(exc).__name__,
                          reason=str(exc)[:160] if isinstance(exc, AssertionError) else 'read_saved_jit_validation_log')
    receipt.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
