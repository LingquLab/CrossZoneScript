"""在独立目录用指定 CANN 9.3 重建原始时钟入口和同版 Host 兼容后端。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
VALIDATION = ROOT / '.exp-validation'
WEEKLY93_MODE = globals().get('WEEKLY93_MODE', False)
CANN = Path('/home/c00996840/pkg/cann-9.3.0' if WEEKLY93_MODE else '/mnt/share/chenxu/cann-9.3.0')
TOOL = Path('/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13')
ORIGINAL = Path('/home/c00996840/ai/ArcVexa/third_party/DeepEP-Ascend')
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'
COMMIT = '1f4270483ebff5553207bbd819223aee625cec85'
REVISION = 'f5ea3045ba7f5c181b10f804f1eabd572db7b431'
JIT_REVISION = 'b1221a174422116944f8566287786b54e1ed32f6'
CLOCK = VALIDATION / ('clock-focused-weekly93-cxx17' if WEEKLY93_MODE else 'clock-focused-cann93-cxx17')
BACKEND = VALIDATION / ('dispatch-backend-weekly93' if WEEKLY93_MODE else 'dispatch-backend-cann93')


def main():
    folder = ROOT / 'run/scripts'
    receipt = folder / ('weekly93-build-result.json' if WEEKLY93_MODE else 'cann93-build-result.json')
    assert not receipt.exists() and not CLOCK.exists() and not BACKEND.exists(), 'prior_cann93_build_requires_inspection'
    if WEEKLY93_MODE:
        installed = json.loads((folder / 'weekly93-install180-result.json').read_text())
        collective = json.loads((folder / 'weekly93-collective-probe-result.json').read_text())
        assert installed['status'] == collective['status'] == 'passed' and collective['probe_results'][0]['collective_passed']
        assert installed['cann_root'] == str(CANN)
        hcomm_hash = installed['key_files_sha256']['lib64/libhcomm.so']
    else:
        preflight = json.loads((folder / 'cann93-preflight-result.json').read_text())
        assert preflight['status'] == 'passed' and preflight['all_eight_hosts_passed'] and preflight['sdk_key_files_identical']
        assert preflight['cann_root'] == str(CANN)
        hcomm_hash = preflight['hosts'][0]['hashes']['lib64/libhcomm.so']
    assert hashlib.sha256((CANN / 'lib64/libhcomm.so').read_bytes()).hexdigest() == hcomm_hash
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    log_path = folder / (('weekly93-build-' if WEEKLY93_MODE else 'cann93-build-') + stamp + '.log')
    report = dict(status='failed', phase='weekly93_clock_dispatch_build' if WEEKLY93_MODE else 'cann93_clock_dispatch_build', cann_root=str(CANN),
        hcomm_sha256=hcomm_hash, commit=COMMIT, backend_revision=REVISION, npu_tests_run=False,
        original_arcvexa_checkout_modified=False, arcvexa_tests_restarted=False, full_package_built=False,
        host_compatibility_patch=True, device_cxx_standard='c++17', host_cxx_standard='c++20',
        uses_official_remote_mem_declaration=True, log=str(log_path))
    stage = 'verify_sources'
    libraries = [str(TOOL / 'lib'), '/home/anaconda3/envs/arc-vexa/lib', str(CANN / 'lib64'),
                 '/usr/lib64', '/usr/local/Ascend/driver/lib64/driver', '/usr/local/Ascend/driver/lib64/common']
    env = dict(os.environ, ASCEND_HOME_PATH=str(CANN), ASCEND_TOOLKIT_HOME=str(CANN),
        ASCEND_OPP_PATH=str(CANN / 'opp'), ASCEND_AICPU_PATH=str(CANN),
        LD_LIBRARY_PATH=':'.join(libraries), CPLUS_INCLUDE_PATH=str(TOOL / 'include'), MAX_JOBS='1',
        PATH=str(TOOL / 'bin') + ':/home/anaconda3/envs/arc-vexa/bin:' + str(CANN / 'bin') + ':/usr/bin:/bin')
    env.pop('PYTHONHOME', None)
    env.pop('PYTHONPATH', None)
    with log_path.open('xb') as log:
        def run(argv, *, cwd=ROOT, configured=False, capture=False, timeout=90):
            if configured:
                argv = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"',
                    'cann93-build', str(CANN / 'set_env.sh'), 'env',
                    *[key + '=' + env[key] for key in ('ASCEND_HOME_PATH', 'ASCEND_TOOLKIT_HOME',
                      'ASCEND_OPP_PATH', 'ASCEND_AICPU_PATH', 'LD_LIBRARY_PATH', 'PATH')],
                    'PYTHONPATH=' + env.get('PYTHONPATH', ''), *map(str, argv)]
            process = subprocess.Popen(list(map(str, argv)), cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE if capture else log, stderr=log, start_new_session=True)
            try:
                out, _ = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                report['timed_out'] = True
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.communicate(timeout=20)
                except subprocess.TimeoutExpired:
                    report['forced_kill'] = True
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate(timeout=10)
                raise
            assert process.returncode == 0, 'command_exit_' + str(process.returncode)
            return out.decode().rstrip('\r\n') if capture else None

        def wrappers(base, official_channel=False):
            flags = ['--sysroot=/', '-B/usr/lib64/', '-L' + str(TOOL / 'lib'),
                     '-Wl,-rpath-link,' + ':'.join(libraries), '-Wl,-rpath,' + ':'.join(libraries[:3])]
            for variable, executable in [('CXX', 'aarch64-conda-linux-gnu-c++'), ('CC', 'aarch64-conda-linux-gnu-cc')]:
                includes = []
                if variable == 'CXX' and official_channel:
                    includes = ['-I' + str(CANN / 'include'), '-include', str(CANN / 'include/hccl/hccl.h'),
                                '-include', str(CANN / 'include/hcomm/hcomm_channel.h')]
                path = base / (variable.lower() + '.sh')
                path.write_text('#!/bin/sh\nexec ' + shlex.join([str(TOOL / 'bin' / executable), *flags, *includes]) + ' "$@"\n')
                path.chmod(0o755)
                env[variable] = str(path)
        try:
            assert run(['git', 'rev-parse', 'HEAD'], capture=True) == COMMIT
            assert not run(['git', 'status', '--porcelain'], capture=True)
            previous_clock = json.loads((VALIDATION / 'clock-focused-cxx17/manifest.json').read_text())
            assert previous_clock['status'] == 'passed' and previous_clock['commit'] == COMMIT
            for name, digest in previous_clock['source_files_sha256'].items():
                assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, 'clock_source_changed'
            assert run(['git', 'rev-parse', 'HEAD'], cwd=ORIGINAL, capture=True) == REVISION
            assert not run(['git', 'status', '--porcelain'], cwd=ORIGINAL, capture=True)
            assert run(['git', 'rev-parse', 'HEAD'], cwd=ORIGINAL / 'third-party/deep_jit', capture=True) == JIT_REVISION
            CLOCK.mkdir()
            BACKEND.mkdir()
            stage = 'compile_clock_bindings'
            # 复用已审阅的原始 API 入口定义；不运行旧构建脚本的 main。
            namespace = dict(__name__='clock_binding_definitions', CXX17_HARNESS=True)
            exec(compile(FOCUSED_BUILD_SOURCE, '<clock_binding_definitions>', 'exec'), namespace)
            cpp, setup = namespace['CPP'], namespace['SETUP']
            assert setup.count('/home/Ascend/cann-9.2.0') == 1
            setup = setup.replace('/home/Ascend/cann-9.2.0', str(CANN))
            site = CLOCK / 'site'
            package = site / 'exp_clock_pr1'
            mega = package / 'mega'
            mega.mkdir(parents=True)
            for name in ('clock_align.py', 'timer.py'):
                (mega / name).write_bytes((ROOT / 'deep_gemm/mega' / name).read_bytes())
            (mega / '__init__.py').write_text('')
            (package / '__init__.py').write_text('import torch\nimport torch_npu\nfrom . import _C\n_C.init('
                + repr('pr1-clock-only-' + COMMIT + ('-weekly93-cxx17' if WEEKLY93_MODE else '-cann93-cxx17')) + ', ' + repr(str(ROOT / 'deep_gemm')) + ')\n')
            (CLOCK / 'clock_binding.cpp').write_text(cpp)
            (CLOCK / 'setup.py').write_text(setup)
            wrappers(CLOCK)
            env['PYTHONPATH'] = str(site)
            env['DG_JIT_CACHE_DIR'] = str(VALIDATION / ('jit-clock-pr1-weekly93-cxx17' if WEEKLY93_MODE else 'jit-clock-pr1-cann93-cxx17'))
            run([PYTHON, '-B', 'setup.py', 'build_ext', '--build-lib', site, '--build-temp', CLOCK / 'objects'],
                cwd=CLOCK, configured=True, timeout=900)
            native = list(package.glob('_C.*.so'))
            assert len(native) == 1
            imported = run([PYTHON, '-B', '-c', 'import exp_clock_pr1; from exp_clock_pr1 import _C; '
                'from exp_clock_pr1.mega.clock_align import ClockAlign; assert callable(ClockAlign); '
                'assert _C._clock_align_mailbox_bytes==128; print("clock_import_passed")'],
                cwd=CLOCK, configured=True, capture=True, timeout=120)
            clock = dict(status='passed', commit=COMMIT, binary=str(native[0]),
                binary_sha256=hashlib.sha256(native[0].read_bytes()).hexdigest(), cann_root=str(CANN),
                source_files_sha256=previous_clock['source_files_sha256'], focused_build_passed=True,
                focused_import_passed=True, source_clean=True, device_cxx_standard='c++17',
                binding_sha256=hashlib.sha256(cpp.encode()).hexdigest(), jit_device_validation_performed=False)
            (CLOCK / 'manifest.json').write_text(json.dumps(clock, indent=2))
            report['clock'] = clock
            stage = 'clone_isolated_dispatch_source'
            source = BACKEND / 'source'
            run(['git', 'clone', '--no-hardlinks', '--no-checkout', ORIGINAL, source], timeout=120)
            run(['git', 'checkout', '--detach', REVISION], cwd=source)
            run(['git', 'remote', 'set-url', 'origin', 'https://github.com/deepseek-ai/DeepEP-Ascend.git'], cwd=source)
            nested = source / 'third-party/deep_jit'
            assert nested.is_dir() and not any(nested.iterdir())
            run(['git', 'clone', '--no-hardlinks', ORIGINAL / 'third-party/deep_jit', nested], timeout=120)
            run(['git', 'checkout', '--detach', JIT_REVISION], cwd=nested)
            run(['git', 'remote', 'set-url', 'origin', 'https://github.com/deepseek-ai/DeepJIT.git'], cwd=nested)
            stage = 'apply_identical_host_patch'
            patch = BACKEND / 'hccl_ubmem_host.patch'
            patch.write_text(HOST_PATCH_SOURCE)
            patch_hash = hashlib.sha256(patch.read_bytes()).hexdigest()
            assert patch_hash == '0f9bbd8ddad2d808f6bca3f2590dc1e8a45a0e3a62844132cc93e8b284d33bda'
            run(['git', 'apply', '--check', '--unidiff-zero', patch], cwd=source)
            run(['git', 'apply', '--unidiff-zero', patch], cwd=source)
            changes = {line[3:] for line in run(['git', 'status', '--porcelain'], cwd=source, capture=True).splitlines()}
            assert changes == {'csrc/kernels/comm/hcomm.hpp', 'csrc/kernels/comm/hccl_ubmem_context.hpp'}
            files = run(['git', 'ls-files', 'deep_ep/include', 'csrc/kernels'], cwd=source, capture=True).splitlines()
            files = sorted(name for name in files if name != 'csrc/kernels/comm/hcomm.hpp')
            def device_hash(checkout):
                value = hashlib.sha256()
                for name in files:
                    value.update(name.encode() + b'\0' + hashlib.sha256((checkout / name).read_bytes()).digest())
                return value.hexdigest()
            assert device_hash(source) == device_hash(ORIGINAL) == 'ff9b3b8de221d9a891ef672ae273cd95a059b65616c3f2467503c526c85d4493'
            stage = 'build_dispatch_backend'
            wrappers(BACKEND, official_channel=True)
            env['PYTHONPATH'] = ''
            wheels = BACKEND / 'wheels'
            wheels.mkdir()
            run([PYTHON, '-m', 'pip', 'wheel', '--no-index', '--no-deps', '--no-build-isolation',
                '--wheel-dir', wheels, source], cwd=source, configured=True, timeout=900)
            artifacts = list(wheels.glob('*.whl'))
            assert len(artifacts) == 1 and '+local' in artifacts[0].name
            target = BACKEND / 'site'
            run([PYTHON, '-m', 'pip', 'install', '--no-index', '--no-deps', '--target', target, artifacts[0]], configured=True)
            stage = 'import_dispatch_backend'
            env['PYTHONPATH'] = str(target)
            run([PYTHON, '-B', '-c', 'import deep_ep; from deep_ep import EPBuffer; '
                'assert callable(EPBuffer.dispatch) and callable(EPBuffer.combine); print(deep_ep.__file__)'],
                cwd=BACKEND, configured=True, capture=True, timeout=120)
            native = list((target / 'deep_ep').glob('_C.*.so'))
            assert len(native) == 1
            assert device_hash(source) == device_hash(ORIGINAL)
            assert not run(['git', 'status', '--porcelain'], cwd=ORIGINAL, capture=True)
            backend = dict(status='passed', backend_revision=REVISION, deep_jit_revision=JIT_REVISION,
                source=str(source), target=str(target), cann_root=str(CANN), patch_sha256=patch_hash,
                binary_sha256=hashlib.sha256(native[0].read_bytes()).hexdigest(),
                device_sources_sha256=device_hash(source), device_sources_unchanged=True,
                uses_official_remote_mem_declaration=True,
                wheel=str(artifacts[0]), wheel_sha256=hashlib.sha256(artifacts[0].read_bytes()).hexdigest())
            (BACKEND / 'manifest.json').write_text(json.dumps(backend, indent=2))
            report.update(status='passed', backend=backend)
        except Exception as exc:
            report.update(status='failed', failed_stage=stage, error_type=type(exc).__name__,
                reason=str(exc)[:180] if isinstance(exc, AssertionError) else 'read_saved_cann93_build_log')
    if report['status'] != 'passed':
        errors = [line[:300] for line in log_path.read_text(errors='replace').splitlines()
            if re.search(r'error:|Error:|undefined reference|cannot find|ModuleNotFoundError|ImportError|undefined symbol', line)
            and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
        report['error_excerpt'] = list(dict.fromkeys(errors[:3] + errors[-2:]))
    receipt.write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
