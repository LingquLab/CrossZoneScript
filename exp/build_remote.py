"""在 180 独立构建 exp PR1 wheel，不初始化设备。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import zipfile

ROOT = Path('/home/c00996840/ai/exp')
PYTHON = Path('/home/anaconda3/envs/arc-vexa/bin/python')
TOOL = Path('/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13')
CANN = Path('/home/Ascend/cann-9.2.0')
COMMIT = '1f4270483ebff5553207bbd819223aee625cec85'


def main():
    folder = ROOT / 'run/scripts'
    folder.mkdir(parents=True, exist_ok=True)
    receipt = folder / 'pr1-build-result.json'
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    log_path = folder / ('pr1-build-' + stamp + '.log')
    report = dict(status='failed', phase='exp_pr1_build', commit=COMMIT, npu_tests_run=False,
                  log=str(log_path), api_import_performed=False)
    stage = 'verify_source'
    with log_path.open('xb') as log:
        def run(argv, *, env=None, cwd=ROOT, timeout=90, capture=False, cann=False):
            if cann:
                argv = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"',
                        'exp-build', str(CANN / 'set_env.sh'), *map(str, argv)]
                # set_env 可能覆盖选择；用内层 env 显式固定本次依赖路径。
                argv = argv[:5] + ['env', 'ASCEND_HOME_PATH=' + str(CANN),
                        'ASCEND_TOOLKIT_HOME=' + str(CANN),
                        'LD_LIBRARY_PATH=' + env['LD_LIBRARY_PATH'], *argv[5:]]
            p = subprocess.Popen(list(map(str, argv)), cwd=cwd, env=env, stdout=subprocess.PIPE if capture else log,
                                 stderr=log, start_new_session=True, stdin=subprocess.DEVNULL)
            try:
                output, _ = p.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGTERM)
                try:
                    p.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.communicate(timeout=10)
                raise
            assert p.returncode == 0, 'command_exit_' + str(p.returncode)
            return output.decode().strip() if capture else None
        try:
            assert not receipt.exists(), 'existing_build_receipt_inspect_before_resuming'
            assert run(['git', 'rev-parse', 'HEAD'], capture=True) == COMMIT
            assert not run(['git', 'status', '--porcelain'], capture=True), 'source_dirty'
            build = ROOT / '.exp-validation/build'
            build.mkdir(parents=True, exist_ok=True)
            deps = ROOT / '.exp-validation/deps'
            deps.mkdir(parents=True, exist_ok=True)
            libdirs = [str(TOOL / 'lib'), str(PYTHON.parent.parent / 'lib'), str(CANN / 'lib64'),
                       '/usr/lib64', '/usr/local/Ascend/driver/lib64/driver',
                       '/usr/local/Ascend/driver/lib64/common']
            flags = ['--sysroot=/', '-B/usr/lib64/', '-L' + str(TOOL / 'lib'),
                     '-Wl,-rpath-link,' + ':'.join(libdirs), '-Wl,-rpath,' + ':'.join(libdirs[:3])]
            env = dict(os.environ, PATH=str(TOOL / 'bin') + ':' + str(PYTHON.parent) + ':' + os.environ.get('PATH', ''),
                       ASCEND_HOME_PATH=str(CANN), ASCEND_TOOLKIT_HOME=str(CANN),
                       LD_LIBRARY_PATH=':'.join(libdirs), MAX_JOBS='1', PYTHONPATH=str(deps),
                       CPLUS_INCLUDE_PATH=str(TOOL / 'include'), CPPFLAGS='-I' + str(TOOL / 'include'))
            env.pop('PYTHONHOME', None)
            for variable, executable in [('CXX', 'aarch64-conda-linux-gnu-c++'), ('CC', 'aarch64-conda-linux-gnu-cc')]:
                wrapper = build / (variable.lower() + '.sh')
                wrapper.write_text('#!/bin/sh\nexec ' + shlex.join([str(TOOL / 'bin' / executable), *flags]) + ' "$@"\n')
                wrapper.chmod(0o755)
                env[variable] = str(wrapper)
            stage = 'inspect_python_dependencies'
            probe = 'import importlib.util,json,importlib.metadata as m; names=["torch","torch_npu","tree_sitter","tree_sitter_cpp","tilelang","ninja"]; print(json.dumps({n:bool(importlib.util.find_spec(n)) for n in names}))'
            present = json.loads(run([PYTHON, '-B', '-c', probe], env=env, cann=True, capture=True))
            report['python_modules_present_before'] = present
            assert present['torch'] and present['torch_npu'], 'torch_dependencies_missing'
            if not present['tree_sitter'] or not present['tree_sitter_cpp']:
                stage = 'prepare_isolated_build_dependencies'
                run([PYTHON, '-m', 'pip', 'install', '--no-deps', '--target', deps,
                     '--index-url', 'https://pypi.org/simple', '--proxy', 'http://141.1.209.5:9999',
                     '--trusted-host', 'pypi.org', '--trusted-host', 'files.pythonhosted.org',
                     'tree-sitter==0.25.2', 'tree-sitter-cpp==0.23.4'], env=env, timeout=180, cann=True)
            stage = 'build_wheel'
            wheels = ROOT / '.exp-validation/wheels'
            wheels.mkdir(exist_ok=True)
            assert not list(wheels.glob('*.whl')), 'existing_wheel_inspect_first'
            run([PYTHON, '-m', 'pip', 'wheel', '--no-index', '--no-deps', '--no-build-isolation',
                 '--wheel-dir', wheels, ROOT], env=env, timeout=840, cann=True)
            artifacts = list(wheels.glob('*.whl'))
            assert len(artifacts) == 1, 'wheel_count'
            wheel = artifacts[0]
            with zipfile.ZipFile(wheel) as package:
                members = [n for n in package.namelist() if n.startswith('deep_gemm/_C.') and n.endswith('.so')]
                assert len(members) == 1, 'native_extension_count'
                binary = package.read(members[0])
            assert binary[:6] == b'\x7fELF\x02\x01' and int.from_bytes(binary[18:20], 'little') == 183
            report.update(wheel=str(wheel), wheel_sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(),
                          native_artifact=dict(member=members[0], bytes=len(binary), architecture='aarch64'))
            stage = 'install_isolated_target'
            target = ROOT / '.exp-validation/site'
            assert not target.exists(), 'existing_install_inspect_first'
            run([PYTHON, '-m', 'pip', 'install', '--no-index', '--no-deps', '--target', target, wheel],
                env=env, cann=True)
            report['target'] = str(target)
            if present['tilelang']:
                stage = 'import_original_package'
                env['PYTHONPATH'] = str(target) + ':' + str(deps)
                imported = json.loads(run([PYTHON, '-B', '-c',
                    'import torch,torch_npu,deep_gemm,json; from deep_gemm.mega.clock_align import ClockAlign; from deep_gemm import _C; assert callable(_C._clock_align_sample); print(json.dumps(dict(module=deep_gemm.__file__,torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),mailbox_bytes=_C._clock_align_mailbox_bytes,samples=_C._clock_align_samples)))'],
                    env=env, cwd=build, timeout=120, cann=True, capture=True))
                report.update(api_import_performed=True, api_import_passed=True, imported=imported)
            else:
                report['runtime_readiness'] = 'requires_ascend_tilelang_dependency'
            assert not run(['git', 'status', '--porcelain'], capture=True), 'source_dirty_after_build'
            report.update(status='passed', source_clean=True, build_passed=True)
        except Exception as exc:
            report.update(status='failed', failed_stage=stage, error_type=type(exc).__name__,
                          reason=str(exc)[:180] if isinstance(exc, AssertionError) else 'read_saved_log')
    if report['status'] != 'passed':
        lines = log_path.read_text(errors='replace').splitlines()
        errors = [line[:300] for line in lines if re.search(r'error:|undefined reference|cannot find|ModuleNotFoundError|ImportError', line)
                  and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
        report['error_excerpt'] = list(dict.fromkeys(errors[:3] + errors[-2:]))
    (folder / ('pr1-build-result-' + stamp + '.json')).write_text(json.dumps(report, indent=2), encoding='utf-8')
    if not receipt.exists():
        receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    raise SystemExit(0 if report['status'] == 'passed' else 1)


if __name__ == '__main__':
    main()
