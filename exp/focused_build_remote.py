"""独立编译 PR 原始时钟 API，避开不相关的 ACLNN/TileLang 包入口。"""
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
PYTHON = Path('/home/anaconda3/envs/arc-vexa/bin/python')
TOOL = Path('/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13')
CANN = Path('/home/Ascend/cann-9.2.0')
COMMIT = '1f4270483ebff5553207bbd819223aee625cec85'
RESUME_MODE = globals().get('RESUME_MODE', '')
RESUMING = RESUME_MODE in ('env', 'math')
CXX17_HARNESS = globals().get('CXX17_HARNESS', False)
CPP = r'''
#include <hccl/hccl.h>
#include <pybind11/pybind11.h>
#include <torch/python.h>
#include "csrc/utils/math.hpp"
#include "csrc/apis/runtime.hpp"
#include "csrc/apis/mega_moe.hpp"
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wunused-function"
#include <torch_npu/csrc/core/npu/NPUStream.h>
#pragma GCC diagnostic pop
aclrtStream deep_gemm::get_current_npu_stream() {
    return c10_npu::getCurrentNPUStream();
}
PYBIND11_MODULE(TORCH_EXTENSION_NAME, m) {
    deep_gemm::config::register_apis(m);
    deep_gemm::mega_moe::register_apis(m);
}
'''
if CXX17_HARNESS:
    CPP = CPP.replace('    deep_gemm::mega_moe::register_apis(m);',
        '    deep_gemm::mega_moe::register_apis(m);\n'
        '    m.def("_clock_benchmark_device_cxx17", [] {\n'
        '        deep_gemm::jit->default_compiler_options.extra_bisheng_flags.emplace_back("-std=c++17");\n'
        '    });')
SETUP = r'''
import os
from pathlib import Path
import torch
import torch_npu
from setuptools import setup
from torch.utils.cpp_extension import CppExtension, BuildExtension
root = Path('/home/c00996840/ai/exp')
cann = Path('/home/Ascend/cann-9.2.0')
npu = Path(torch_npu.__file__).parent
setup(name='exp-clock-pr1-harness', version='0.0.0',
    ext_modules=[CppExtension('exp_clock_pr1._C', ['clock_binding.cpp'],
        include_dirs=[str(root), str(cann/'include'), str(npu/'include'),
            str(npu/'include/third_party/acl/inc'), str(root/'deep_gemm/include'),
            str(root/'third-party/deep-jit/include'), str(root/'third-party/magic_enum/include')],
        library_dirs=[str(cann/'lib64'), str(npu/'lib')],
        libraries=['ascendcl','hccl_fwk','hccl','hcomm','torch_npu','opapi','dl'],
        extra_compile_args=['-std=c++20','-O3','-g1','-fPIC','-Wno-psabi','-Wno-deprecated-declarations',
            '-D_GLIBCXX_USE_CXX11_ABI='+str(int(torch.compiled_with_cxx11_abi()))],
        extra_link_args=['-Wl,-Bsymbolic-functions'])],
    cmdclass={'build_ext': BuildExtension})
'''


def main():
    folder = ROOT / 'run/scripts'
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    receipt = folder / ('pr1-clock-focused-cxx17-build-result.json' if CXX17_HARNESS else 'pr1-clock-focused-build-result.json')
    log_path = folder / ('pr1-clock-focused-build-' + stamp + '.log')
    report = dict(status='failed', phase='exp_pr1_clock_focused_build', commit=COMMIT,
                  npu_tests_run=False, full_package_built=False, full_package_imported=False, log=str(log_path))
    report['device_cxx_standard'] = 'c++17' if CXX17_HARNESS else 'c++20'
    stage = 'verify_previous_effects'
    with log_path.open('xb') as log:
        def run(argv, env=None, cwd=ROOT, timeout=90, capture=False):
            if env is not None:
                argv = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"',
                        'exp-clock', str(CANN / 'set_env.sh'), 'env',
                        'ASCEND_HOME_PATH=' + str(CANN), 'ASCEND_TOOLKIT_HOME=' + str(CANN),
                        'LD_LIBRARY_PATH=' + env['LD_LIBRARY_PATH'], 'PYTHONPATH=' + env['PYTHONPATH'],
                        *map(str, argv)]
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
            previous = json.loads((folder / 'pr1-build-result.json').read_text())
            assert previous['status'] == 'failed' and previous['failed_stage'] == 'build_wheel'
            if CXX17_HARNESS:
                probe = json.loads((folder / 'clock-jit-toolchain-probe.json').read_text())
                assert probe['status'] == 'passed' and probe['selected_variant'] == 'system_cxx17'
                assert probe['selected_extra_flags'] == ['-std=c++17']
            if receipt.exists():
                assert RESUMING, 'prior_focused_build_inspect_first'
                prior = json.loads(receipt.read_text())
                assert prior['status'] == 'failed' and prior['failed_stage'] == 'compile_original_clock_bindings'
                prior_log = Path(prior['log']).read_text()
                expected = 'ASCEND_OPP_PATH environment variable is not set' if RESUME_MODE == 'env' else "'ceil_div' was not declared"
                assert expected in prior_log, 'unexpected_previous_failure'
                report['resumed_from'] = dict(log=prior['log'], failed_stage=prior['failed_stage'])
            else:
                assert not RESUMING, 'missing_expected_resume_receipt'
            assert run(['git', 'rev-parse', 'HEAD'], capture=True) == COMMIT
            assert not run(['git', 'status', '--porcelain'], capture=True), 'source_dirty'
            base = ROOT / ('.exp-validation/clock-focused-cxx17' if CXX17_HARNESS else '.exp-validation/clock-focused')
            assert RESUMING or not base.exists(), 'existing_focused_directory_inspect_first'
            base.mkdir(exist_ok=RESUMING)
            if RESUMING:
                old_cpp = (base / 'clock_binding.cpp').read_text()
                expected_cpp = CPP.replace('#include "csrc/utils/math.hpp"\n', '') if RESUME_MODE == 'math' else CPP
                assert old_cpp == expected_cpp, 'binding_changed'
                assert (base / 'setup.py').read_text() == SETUP, 'setup_changed'
                assert not list((base / 'site').rglob('*.so')), 'unexpected_native_artifact'
                processes = run(['ps', '-eo', 'pid=,args='], capture=True)
                assert not any(str(base) in line and any(word in line for word in ('setup.py', 'cc1plus', 'build_ext', 'ninja'))
                               for line in processes.splitlines()), 'active_build_requires_inspection'
                if old_cpp != CPP:
                    (base / ('clock_binding.prior-' + stamp + '.txt')).write_text(old_cpp)
            site = base / 'site'
            package = site / 'exp_clock_pr1'
            mega = package / 'mega'
            mega.mkdir(parents=True, exist_ok=RESUMING)
            inputs = ['deep_gemm/mega/clock_align.py', 'deep_gemm/mega/timer.py',
                      'deep_gemm/include/deep_gemm/clock_align.hpp', 'csrc/jit_kernels/clock_align.hpp',
                      'csrc/apis/mega_moe.hpp', 'csrc/backends/hccl.hpp', 'csrc/backends/urma.hpp',
                      'csrc/jit/jit.hpp', 'csrc/apis/runtime.hpp', 'csrc/utils/math.hpp']
            hashes = {relative: hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() for relative in inputs}
            for name in ('clock_align.py', 'timer.py'):
                (mega / name).write_bytes((ROOT / 'deep_gemm/mega' / name).read_bytes())
            (mega / '__init__.py').write_text('', encoding='utf-8')
            (package / '__init__.py').write_text(
                'import torch\nimport torch_npu\nfrom . import _C\n'
                + '_C.init(' + repr('pr1-clock-only-' + COMMIT + ('-cxx17' if CXX17_HARNESS else '')) + ', '
                + repr(str(ROOT / 'deep_gemm')) + ')\n', encoding='utf-8')
            (base / 'clock_binding.cpp').write_text(CPP, encoding='utf-8')
            (base / 'setup.py').write_text(SETUP, encoding='utf-8')
            libdirs = [str(TOOL / 'lib'), str(PYTHON.parent.parent / 'lib'), str(CANN / 'lib64'),
                       '/usr/lib64', '/usr/local/Ascend/driver/lib64/driver',
                       '/usr/local/Ascend/driver/lib64/common']
            flags = ['--sysroot=/', '-B/usr/lib64/', '-L' + str(TOOL / 'lib'),
                     '-Wl,-rpath-link,' + ':'.join(libdirs), '-Wl,-rpath,' + ':'.join(libdirs[:3])]
            env = dict(os.environ, ASCEND_HOME_PATH=str(CANN), ASCEND_TOOLKIT_HOME=str(CANN),
                       PATH=str(TOOL / 'bin') + ':' + str(PYTHON.parent) + ':' + os.environ.get('PATH', ''),
                       LD_LIBRARY_PATH=':'.join(libdirs), CPLUS_INCLUDE_PATH=str(TOOL / 'include'),
                       MAX_JOBS='1', PYTHONPATH=str(site))
            env.pop('PYTHONHOME', None)
            if CXX17_HARNESS:
                env['DG_JIT_CACHE_DIR'] = str(ROOT / '.exp-validation/jit-clock-pr1-cxx17')
            for variable, executable in [('CXX', 'aarch64-conda-linux-gnu-c++'), ('CC', 'aarch64-conda-linux-gnu-cc')]:
                wrapper = base / (variable.lower() + '.sh')
                wrapper.write_text('#!/bin/sh\nexec ' + shlex.join([str(TOOL / 'bin' / executable), *flags]) + ' "$@"\n')
                wrapper.chmod(0o755)
                env[variable] = str(wrapper)
            stage = 'compile_original_clock_bindings'
            run([PYTHON, '-B', 'setup.py', 'build_ext', '--build-lib', site, '--build-temp', base / 'objects'],
                env=env, cwd=base, timeout=840)
            binaries = list(package.glob('_C.*.so'))
            assert len(binaries) == 1, 'extension_count'
            stage = 'import_focused_clock_api'
            imported = json.loads(run([PYTHON, '-B', '-c',
                'import json,exp_clock_pr1; from exp_clock_pr1 import _C; from exp_clock_pr1.mega.clock_align import ClockAlign,estimate_offset; assert callable(_C._clock_align_sample); assert callable(ClockAlign); print(json.dumps(dict(module=exp_clock_pr1.__file__,mailbox_bytes=_C._clock_align_mailbox_bytes,samples=_C._clock_align_samples)))'],
                env=env, cwd=base, capture=True, timeout=120))
            for name in ('clock_align.py', 'timer.py'):
                assert hashlib.sha256((mega / name).read_bytes()).hexdigest() == hashes['deep_gemm/mega/' + name]
            assert not run(['git', 'status', '--porcelain'], capture=True)
            report.update(status='passed', focused_build_passed=True, focused_import_passed=True,
                          imported=imported, site=str(site), source_clean=True, source_files_sha256=hashes,
                          binary=str(binaries[0]), binary_sha256=hashlib.sha256(binaries[0].read_bytes()).hexdigest(),
                          cann_root=str(CANN), binding_sha256=hashlib.sha256(CPP.encode()).hexdigest(),
                          scope='original_clock_api_via_private_harness_no_full_package')
            if CXX17_HARNESS:
                stage = 'single_device_jit_compile_load'
                inventory = dict(version=1, defaults=dict(devices=[0], probe_timeout_seconds=12),
                                 environments=[dict(name='clock-jit-local', ssh='local')])
                def occupancy():
                    p = subprocess.run(['python3', '-B', '-c', STATUS_SOURCE, '-'],
                        input=json.dumps(inventory).encode(), stdout=subprocess.PIPE, stderr=log, timeout=60)
                    log.write(p.stdout)
                    data = json.loads(p.stdout)
                    assert p.returncode == 0 and data.get('safe_to_use') is True, 'device0_not_confirmed_idle'
                    return data['safe_to_use']
                report['device0_idle_before_jit'] = occupancy()
                report['jit_device_initialization_performed'] = True
                try:
                    run([PYTHON, '-B', '-c',
                        'import torch,torch_npu; from exp_clock_pr1 import _C; '
                        'torch.npu.set_device(0); _C._clock_benchmark_device_cxx17(); '
                        '_C._clock_align_warmup(); torch.npu.synchronize(); torch.npu.empty_cache(); '
                        'print("CLOCK_JIT_CXX17_COMPILE_LOAD_PASSED")'],
                        env=env, cwd=base, timeout=180)
                    report['single_device_jit_compile_load_passed'] = True
                finally:
                    report['device0_idle_after_jit'] = occupancy()
                report['device_kernels_launched'] = False
            (base / 'manifest.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        except Exception as exc:
            report.update(status='failed', failed_stage=stage, error_type=type(exc).__name__,
                          reason=str(exc)[:180] if isinstance(exc, AssertionError) else 'read_saved_log')
    if report['status'] != 'passed':
        errors = [line[:280] for line in log_path.read_text(errors='replace').splitlines()
                  if re.search(r'error:|undefined reference|cannot find|ImportError|ModuleNotFoundError|undefined symbol', line)
                  and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
        report['error_excerpt'] = list(dict.fromkeys(errors[:3] + errors[-2:]))
    (folder / ('pr1-clock-focused-result-' + stamp + '.json')).write_text(json.dumps(report, indent=2), encoding='utf-8')
    if RESUMING and receipt.exists():
        archived = folder / ('pr1-clock-focused-build-prior-' + stamp + '.json')
        assert not archived.exists()
        archived.write_bytes(receipt.read_bytes())
        receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')
    elif not receipt.exists():
        receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    raise SystemExit(0 if report['status'] == 'passed' else 1)


if __name__ == '__main__':
    main()
