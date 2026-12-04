"""在 exp 的隔离副本构建 DeepEP Host 兼容后端，不运行 NPU、不修改 ArcVexa。"""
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
ORIGINAL = Path('/home/c00996840/ai/ArcVexa/third_party/DeepEP-Ascend')
BASE = ROOT / '.exp-validation/dispatch-backend'
SOURCE = BASE / 'source'
TOOL = Path('/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13')
CANN = Path('/home/Ascend/cann-9.2.0')
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'
REVISION = 'f5ea3045ba7f5c181b10f804f1eabd572db7b431'
JIT_REVISION = 'b1221a174422116944f8566287786b54e1ed32f6'


def main():
    receipt = ROOT / 'run/scripts/dispatch-backend-build-result.json'
    assert not receipt.exists() and not BASE.exists(), 'existing_backend_build_inspect_first'
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    log_path = ROOT / 'run/scripts' / ('dispatch-backend-build-' + stamp + '.log')
    report = dict(status='failed', phase='exp_dispatch_backend_build', npu_tests_run=False,
                  backend_revision=REVISION, host_compatibility_patch=True, log=str(log_path),
                  original_arcvexa_checkout_modified=False, arcvexa_tests_restarted=False)
    stage = 'verify_original_source'
    with log_path.open('xb') as log:
        def run(argv, *, env=None, cwd=ROOT, timeout=90, capture=False):
            if env is not None:
                argv = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"',
                    'exp-dispatch-build', str(CANN / 'set_env.sh'), 'env',
                    'ASCEND_HOME_PATH=' + str(CANN), 'ASCEND_TOOLKIT_HOME=' + str(CANN),
                    'LD_LIBRARY_PATH=' + env['LD_LIBRARY_PATH'], 'PYTHONPATH=' + env.get('PYTHONPATH', ''), *map(str, argv)]
            p = subprocess.Popen(list(map(str, argv)), cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE if capture else log, stderr=log, start_new_session=True)
            try:
                out, _ = p.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGTERM)
                try:
                    p.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.communicate(timeout=10)
                raise
            assert p.returncode == 0, 'command_exit_' + str(p.returncode)
            return out.decode().strip() if capture else None
        try:
            assert run(['git', 'rev-parse', 'HEAD'], cwd=ORIGINAL, capture=True) == REVISION
            assert not run(['git', 'status', '--porcelain'], cwd=ORIGINAL, capture=True)
            assert not run(['git', 'ls-tree', '--name-only', 'HEAD', 'AGENTS.md'], cwd=ORIGINAL, capture=True)
            assert hashlib.sha256((ORIGINAL / 'csrc/kernels/comm/hcomm.hpp').read_bytes()).hexdigest() == 'b32c9958d53041caf2a38c9141b62ecdbe6faac755077856f9c231af1b079ce0'
            assert run(['git', 'rev-parse', 'HEAD'], cwd=ORIGINAL / 'third-party/deep_jit', capture=True) == JIT_REVISION
            BASE.mkdir()
            stage = 'clone_isolated_source'
            run(['git', 'clone', '--no-hardlinks', '--no-checkout', ORIGINAL, SOURCE], timeout=120)
            run(['git', 'checkout', '--detach', REVISION], cwd=SOURCE)
            run(['git', 'remote', 'set-url', 'origin', 'https://github.com/deepseek-ai/DeepEP-Ascend.git'], cwd=SOURCE)
            nested = SOURCE / 'third-party/deep_jit'
            # 空子模块目录由 clone 建立；仅复制已有的固定依赖，不发起网络下载。
            assert nested.is_dir() and not any(nested.iterdir())
            run(['git', 'clone', '--no-hardlinks', ORIGINAL / 'third-party/deep_jit', nested], timeout=120)
            run(['git', 'checkout', '--detach', JIT_REVISION], cwd=nested)
            run(['git', 'remote', 'set-url', 'origin', 'https://github.com/deepseek-ai/DeepJIT.git'], cwd=nested)
            assert not run(['git', 'status', '--porcelain'], cwd=SOURCE, capture=True)
            files = run(['git', 'ls-files', 'deep_ep/include', 'csrc/kernels'], cwd=SOURCE, capture=True).splitlines()
            files = [name for name in files if name != 'csrc/kernels/comm/hcomm.hpp']
            def device_hash():
                digest = hashlib.sha256()
                for name in sorted(files):
                    digest.update(name.encode() + b'\0' + hashlib.sha256((SOURCE / name).read_bytes()).digest())
                return digest.hexdigest()
            before = device_hash()
            stage = 'apply_host_compatibility'
            patch = BASE / 'hccl_ubmem_host.patch'
            patch.write_text(HOST_PATCH_SOURCE, encoding='utf-8')
            assert hashlib.sha256(patch.read_bytes()).hexdigest() == '0f9bbd8ddad2d808f6bca3f2590dc1e8a45a0e3a62844132cc93e8b284d33bda'
            run(['git', 'apply', '--check', '--unidiff-zero', patch], cwd=SOURCE)
            run(['git', 'apply', '--unidiff-zero', patch], cwd=SOURCE)
            assert hashlib.sha256((SOURCE / 'csrc/kernels/comm/hcomm.hpp').read_bytes()).hexdigest() == '3b23381e8c65664f7498002047af80b5b965bc10bda72cc857b044ed58d6cd16'
            assert device_hash() == before, 'device_sources_changed'
            changes = [line[3:] for line in run(['git', 'status', '--porcelain'], cwd=SOURCE, capture=True).splitlines()]
            assert set(changes) == {'csrc/kernels/comm/hcomm.hpp', 'csrc/kernels/comm/hccl_ubmem_context.hpp'}
            exports = run(['nm', '-D', '--defined-only', CANN / 'lib64/libhcomm.so'], capture=True)
            for name in ('HcclGetRootInfo', 'HcclCommInitRootInfo', 'HcclCommMemReg', 'HcclCommDestroy',
                         'HcclRankGraphGetLayers', 'HcclRankGraphGetRanksByLayer', 'HcclRankGraphGetLinks',
                         'HcclChannelAcquire', 'HcclChannelGetRemoteMems'):
                assert re.search(r'\b' + name + r'(?:@@?[^\s]+)?$', exports, re.M), 'missing_required_api_' + name
            libraries = [str(TOOL / 'lib'), '/home/anaconda3/envs/arc-vexa/lib', str(CANN / 'lib64'),
                         '/usr/lib64', '/usr/local/Ascend/driver/lib64/driver', '/usr/local/Ascend/driver/lib64/common']
            flags = ['--sysroot=/', '-B/usr/lib64/', '-L' + str(TOOL / 'lib'),
                     '-Wl,-rpath-link,' + ':'.join(libraries), '-Wl,-rpath,' + ':'.join(libraries[:3])]
            env = dict(os.environ, ASCEND_HOME_PATH=str(CANN), ASCEND_TOOLKIT_HOME=str(CANN),
                       LD_LIBRARY_PATH=':'.join(libraries), CPLUS_INCLUDE_PATH=str(TOOL / 'include'),
                       PATH=str(TOOL / 'bin') + ':/home/anaconda3/envs/arc-vexa/bin:' + os.environ.get('PATH', ''),
                       MAX_JOBS='1')
            env.pop('PYTHONHOME', None)
            env.pop('PYTHONPATH', None)
            for variable, executable in [('CXX', 'aarch64-conda-linux-gnu-c++'), ('CC', 'aarch64-conda-linux-gnu-cc')]:
                wrapper = BASE / (variable.lower() + '.sh')
                include = ['-I' + str(CANN / 'include'), '-include', str(CANN / 'include/hccl/hccl.h')] if variable == 'CXX' else []
                wrapper.write_text('#!/bin/sh\nexec ' + shlex.join([str(TOOL / 'bin' / executable), *flags, *include]) + ' "$@"\n')
                wrapper.chmod(0o755)
                env[variable] = str(wrapper)
            stage = 'build_compatibility_wheel'
            wheels = BASE / 'wheels'
            wheels.mkdir()
            run([PYTHON, '-m', 'pip', 'wheel', '--no-index', '--no-deps', '--no-build-isolation',
                 '--wheel-dir', wheels, SOURCE], env=env, cwd=SOURCE, timeout=900)
            artifacts = list(wheels.glob('*.whl'))
            assert len(artifacts) == 1 and '+local' in artifacts[0].name, 'compatibility_provenance_missing'
            wheel = artifacts[0]
            stage = 'install_isolated_backend'
            target = BASE / 'site'
            run([PYTHON, '-m', 'pip', 'install', '--no-index', '--no-deps', '--target', target, wheel], env=env)
            stage = 'import_backend'
            env['PYTHONPATH'] = str(target)
            imported = json.loads(run([PYTHON, '-B', '-c',
                'import json,pathlib,deep_ep; from deep_ep import EPBuffer; assert callable(EPBuffer.dispatch) and callable(EPBuffer.combine); '
                'print(json.dumps(dict(module=deep_ep.__file__,version=deep_ep.__version__)))'],
                env=env, cwd=BASE, capture=True, timeout=120))
            assert device_hash() == before
            assert not run(['git', 'status', '--porcelain'], cwd=ORIGINAL, capture=True)
            report.update(status='passed', native_build_passed=True, import_passed=True, imported=imported,
                source=str(SOURCE), target=str(target), wheel=str(wheel), wheel_sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(),
                patch_sha256=hashlib.sha256(patch.read_bytes()).hexdigest(), device_sources_sha256=before,
                device_sources_unchanged=True, deep_jit_revision=JIT_REVISION,
                binary_sha256=hashlib.sha256(next((target / 'deep_ep').glob('_C.*.so')).read_bytes()).hexdigest())
            (BASE / 'manifest.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        except Exception as exc:
            report.update(status='failed', failed_stage=stage, error_type=type(exc).__name__,
                          reason=str(exc)[:180] if isinstance(exc, AssertionError) else 'read_saved_backend_build_log')
    if report['status'] != 'passed':
        errors = [line[:300] for line in log_path.read_text(errors='replace').splitlines()
                  if re.search(r'error:|Error:|undefined reference|cannot find|ModuleNotFoundError|ImportError|undefined symbol', line)
                  and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
        report['error_excerpt'] = list(dict.fromkeys(errors[:3] + errors[-2:]))
    receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
