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
RESUME_HOST_CHECK = globals().get('RESUME_HOST_CHECK', False)
RESUME_DECLARATION = globals().get('RESUME_DECLARATION', False)


def main():
    receipt = ROOT / 'run/scripts/dispatch-backend-build-result.json'
    if receipt.exists() or BASE.exists():
        assert RESUME_HOST_CHECK and receipt.exists() and BASE.is_dir(), 'existing_backend_build_inspect_first'
        prior = json.loads(receipt.read_text())
        expected_stage = 'build_compatibility_wheel' if RESUME_DECLARATION else 'apply_host_compatibility'
        assert prior['status'] == 'failed' and prior['failed_stage'] == expected_stage
        if RESUME_DECLARATION:
            assert any('HcommChannelGetRemoteMems' in line for line in prior['error_excerpt'])
        assert not list((BASE / 'wheels').glob('*.whl')), 'unexpected_wheel_requires_inspection'
    else:
        assert not RESUME_HOST_CHECK, 'expected_prior_build_missing'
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
            return out.decode().rstrip('\r\n') if capture else None
        try:
            assert run(['git', 'rev-parse', 'HEAD'], cwd=ORIGINAL, capture=True) == REVISION
            assert not run(['git', 'status', '--porcelain'], cwd=ORIGINAL, capture=True)
            assert not run(['git', 'ls-tree', '--name-only', 'HEAD', 'AGENTS.md'], cwd=ORIGINAL, capture=True)
            assert hashlib.sha256((ORIGINAL / 'csrc/kernels/comm/hcomm.hpp').read_bytes()).hexdigest() == 'b32c9958d53041caf2a38c9141b62ecdbe6faac755077856f9c231af1b079ce0'
            assert run(['git', 'rev-parse', 'HEAD'], cwd=ORIGINAL / 'third-party/deep_jit', capture=True) == JIT_REVISION
            nested = SOURCE / 'third-party/deep_jit'
            if RESUME_HOST_CHECK:
                stage = 'verify_partial_host_patch'
                assert run(['git', 'rev-parse', 'HEAD'], cwd=SOURCE, capture=True) == REVISION, 'resume_revision_changed'
                assert run(['git', 'rev-parse', 'HEAD'], cwd=nested, capture=True) == JIT_REVISION, 'resume_jit_revision_changed'
                actual = hashlib.sha256((SOURCE / 'csrc/kernels/comm/hcomm.hpp').read_bytes()).hexdigest()
                assert actual == '3b23381e8c65664f7498002047af80b5b965bc10bda72cc857b044ed58d6cd16', 'resume_patched_header_hash_' + actual
                added = hashlib.sha256((SOURCE / 'csrc/kernels/comm/hccl_ubmem_context.hpp').read_bytes()).hexdigest()
                assert added == 'eb2f40e31575d8fdb8f33818dd6884b2c2670769998ef0cda6144a268de3c914', 'resume_added_header_hash_' + added
                processes = run(['ps', '-eo', 'pid=,args='], capture=True)
                assert not any(str(BASE) in line and any(word in line for word in ('pip wheel', 'setup.py', 'cc1plus', 'build_ext'))
                               for line in processes.splitlines()), 'active_backend_build_requires_inspection'
                report['resumed_from'] = dict(log=prior['log'], failed_stage=prior['failed_stage'], patch_already_applied=True)
            else:
                BASE.mkdir()
                stage = 'clone_isolated_source'
                run(['git', 'clone', '--no-hardlinks', '--no-checkout', ORIGINAL, SOURCE], timeout=120)
                run(['git', 'checkout', '--detach', REVISION], cwd=SOURCE)
                run(['git', 'remote', 'set-url', 'origin', 'https://github.com/deepseek-ai/DeepEP-Ascend.git'], cwd=SOURCE)
                # 空子模块目录由 clone 建立；仅复制已有的固定依赖，不发起网络下载。
                assert nested.is_dir() and not any(nested.iterdir()), 'unexpected_nested_checkout'
                run(['git', 'clone', '--no-hardlinks', ORIGINAL / 'third-party/deep_jit', nested], timeout=120)
                run(['git', 'checkout', '--detach', JIT_REVISION], cwd=nested)
                run(['git', 'remote', 'set-url', 'origin', 'https://github.com/deepseek-ai/DeepJIT.git'], cwd=nested)
                assert not run(['git', 'status', '--porcelain'], cwd=SOURCE, capture=True)
            files = run(['git', 'ls-files', 'deep_ep/include', 'csrc/kernels'], cwd=SOURCE, capture=True).splitlines()
            files = [name for name in files if name != 'csrc/kernels/comm/hcomm.hpp']
            def device_hash(checkout=SOURCE):
                digest = hashlib.sha256()
                for name in sorted(files):
                    digest.update(name.encode() + b'\0' + hashlib.sha256((checkout / name).read_bytes()).digest())
                return digest.hexdigest()
            before = device_hash(ORIGINAL)
            assert device_hash() == before, 'resume_device_sources_changed'
            stage = 'apply_host_compatibility'
            patch = BASE / 'hccl_ubmem_host.patch'
            if not RESUME_HOST_CHECK:
                patch.write_text(HOST_PATCH_SOURCE, encoding='utf-8')
            assert hashlib.sha256(patch.read_bytes()).hexdigest() == '0f9bbd8ddad2d808f6bca3f2590dc1e8a45a0e3a62844132cc93e8b284d33bda'
            if not RESUME_HOST_CHECK:
                run(['git', 'apply', '--check', '--unidiff-zero', patch], cwd=SOURCE)
                run(['git', 'apply', '--unidiff-zero', patch], cwd=SOURCE)
            assert hashlib.sha256((SOURCE / 'csrc/kernels/comm/hcomm.hpp').read_bytes()).hexdigest() == '3b23381e8c65664f7498002047af80b5b965bc10bda72cc857b044ed58d6cd16'
            assert device_hash() == before, 'device_sources_changed'
            changes = [line[3:] for line in run(['git', 'status', '--porcelain'], cwd=SOURCE, capture=True).splitlines()]
            assert set(changes) == {'csrc/kernels/comm/hcomm.hpp', 'csrc/kernels/comm/hccl_ubmem_context.hpp'}, 'unexpected_changed_paths_' + repr(changes)
            exports = run(['nm', '-D', '--defined-only', CANN / 'lib64/libhcomm.so'], capture=True)
            for name in ('HcclGetRootInfo', 'HcclCommInitRootInfo', 'HcclCommMemReg', 'HcclCommDestroy',
                         'HcclRankGraphGetLayers', 'HcclRankGraphGetRanksByLayer', 'HcclRankGraphGetLinks',
                         'HcclChannelAcquire', 'HcclChannelGetRemoteMems'):
                assert re.search(r'\b' + name + r'(?:@@?[^\s]+)?$', exports, re.M), 'missing_required_api_' + name
            stage = 'verify_vendor_api_declaration'
            assert hashlib.sha256((CANN / 'lib64/libhcomm.so').read_bytes()).hexdigest() == 'a84d76e3d408cfcdbff2662823cd3b049b7ea638eb8ed421f22f052efb46d6c8'
            assert re.search(r'\bHcommChannelGetRemoteMems(?:@@?[^\s]+)?$', exports, re.M), 'vendor_api_not_exported'
            declaration = BASE / 'hcomm_remote_mems_compat.hpp'
            assert hashlib.sha256(HCOMM_REMOTE_DECLARATION.encode()).hexdigest() == '59dfc97686c0c50bfe0ffc08c6cc3b930fb99be378f5bfa4d50eca775796c6f9'
            declaration.write_text(HCOMM_REMOTE_DECLARATION, encoding='utf-8')
            report['vendor_declaration_sha256'] = hashlib.sha256(declaration.read_bytes()).hexdigest()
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
                include = ['-I' + str(CANN / 'include'), '-include', str(CANN / 'include/hccl/hccl.h'), '-include', str(declaration)] if variable == 'CXX' else []
                text = '#!/bin/sh\nexec ' + shlex.join([str(TOOL / 'bin' / executable), *flags, *include]) + ' "$@"\n'
                wrapper = BASE / (variable.lower() + '-' + hashlib.sha256(text.encode()).hexdigest()[:12] + '.sh')
                wrapper.write_text(text)
                wrapper.chmod(0o755)
                env[variable] = str(wrapper)
            stage = 'build_compatibility_wheel'
            wheels = BASE / 'wheels'
            wheels.mkdir(exist_ok=RESUME_HOST_CHECK)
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
    if RESUME_HOST_CHECK:
        receipt.with_name('dispatch-backend-build-prior-' + stamp + '.json').write_bytes(receipt.read_bytes())
    receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
