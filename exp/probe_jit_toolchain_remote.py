"""仅编译原始时钟 kernel，比较 BiSheng 的标准库头文件选择。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
TOOL = Path('/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13')
CANN = Path('/home/Ascend/cann-9.2.0')
RESUME_CANN_ENV = globals().get('RESUME_CANN_ENV', False)
CXX17_PROBE = globals().get('CXX17_PROBE', False)


def main():
    receipt = ROOT / 'run/scripts/clock-jit-toolchain-probe.json'
    if receipt.exists():
        assert RESUME_CANN_ENV or CXX17_PROBE, 'existing_probe_inspect_first'
        prior = json.loads(receipt.read_text())
        assert prior['status'] == 'failed' and prior['npu_tests_run'] is False
        if CXX17_PROBE:
            assert all(not row['passed'] for row in prior['variants'])
            assert any('stl_pair.h' in error for row in prior['variants'] for kernel in row['kernels'] for error in kernel['errors'])
        else:
            assert all('cannot find ASCEND_HOME_PATH' in error for row in prior['variants']
                       for kernel in row['kernels'] for error in kernel['errors']), 'unexpected_prior_probe_failure'
        archived = receipt.with_name('clock-jit-toolchain-probe-prior-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S') + '.json')
        archived.write_bytes(receipt.read_bytes())
    else:
        assert not RESUME_CANN_ENV and not CXX17_PROBE, 'expected_prior_probe_missing'
    previous = json.loads((ROOT / 'run/scripts/clock-ep64-run-result.json').read_text())
    assert previous['run_id'] == 'clock-pr1-ep64-20261204_203805' and previous['status'] == 'failed'
    assert previous['ranks_passed'] == 0 and previous['all_64_devices_idle_after'] is True
    folder = ROOT / '.exp-validation' / ('clock-jit-compile-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    header = ROOT / 'csrc/jit_kernels/clock_align.hpp'
    assert hashlib.sha256(header.read_bytes()).hexdigest() == '4f5d3eb1b054b34ccfff7e97392c6e115003357bf03f9daed1c55e3eed74b3ce'
    source = header.read_text()
    for label, name in [('sync', 'compile_sync'), ('sleep', 'compile_sleep_until')]:
        code = source.split('static auto ' + name + '() {', 1)[1].split('R"(', 1)[1].split(')"', 1)[0]
        (folder / (label + '.asc')).write_text(code)
    pairs = list(TOOL.rglob('bits/stl_pair.h'))
    assert len(pairs) == 1, 'gcc13_stl_pair_location_ambiguous'
    cpp = pairs[0].parent.parent
    configs = list(cpp.rglob('bits/c++config.h'))
    if not configs:
        configs = list(TOOL.rglob('bits/c++config.h'))
    assert len(configs) == 1, 'gcc13_config_location_ambiguous'
    include_paths = [str(cpp), str(configs[0].parent.parent), str(cpp / 'backward')]
    include_paths = list(dict.fromkeys(include_paths))
    common = [str(CANN / 'bin/bisheng'), '-O2', '--npu-arch=dav-3510', '--cce-aicore-only',
              '-mllvm', '-enable-hiipu-vf-loop-unroll', '-mllvm', '-cce-aicore-dcpreload-args=false',
              '--cce-disable-vf-stack-reserved-ubuf', '-std=c++20',
              '-I' + str(ROOT / 'deep_gemm/include'), '-I' + str(CANN / 'aarch64-linux/asc/include/adv_api')]
    variants = [('system_default', [], ''), ('gcc13_headers', [], ':'.join(include_paths)),
                ('system_legacy_concepts', ['-D__cpp_concepts=201907L'], '')]
    if CXX17_PROBE:
        variants = [('system_cxx17', ['-std=c++17'], ''),
                    ('gcc13_cxx17', ['-std=c++17'], ':'.join(include_paths))]
    results, selected = [], None
    for label, extra, include in variants:
        env = dict(os.environ)
        if include:
            env['CPLUS_INCLUDE_PATH'] = include
        else:
            env.pop('CPLUS_INCLUDE_PATH', None)
        env['LD_LIBRARY_PATH'] = str(TOOL / 'lib') + ':' + str(CANN / 'lib64') + ':' + env.get('LD_LIBRARY_PATH', '')
        row = dict(variant=label, cplus_include_path=include, extra_flags=extra, kernels=[])
        for kernel in ('sync', 'sleep'):
            command = common + extra + [str(folder / (kernel + '.asc')), '-o', str(folder / (label + '-' + kernel + '.rel.o'))]
            command = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"',
                       'exp-clock-compile', str(CANN / 'set_env.sh'), 'env',
                       'ASCEND_HOME_PATH=' + str(CANN), 'ASCEND_TOOLKIT_HOME=' + str(CANN),
                       'LD_LIBRARY_PATH=' + env['LD_LIBRARY_PATH'], 'CPLUS_INCLUDE_PATH=' + include, *command]
            path = folder / (label + '-' + kernel + '.log')
            with path.open('xb') as log:
                p = subprocess.Popen(command, env=env, cwd=folder, stdout=log, stderr=log, start_new_session=True)
                try:
                    code = p.wait(timeout=75)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGTERM)
                    try:
                        p.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(p.pid, signal.SIGKILL)
                        p.wait(timeout=5)
                    code = 124
            lines = path.read_text(errors='replace').splitlines()
            errors = list(dict.fromkeys(line[:360] for line in lines if re.search(r'\berror:|fatal error:|unknown argument|unsupported option', line)))
            row['kernels'].append(dict(kernel=kernel, compile_exit_code=code, log=str(path), errors=errors[:3]))
            if code:
                break
        row['passed'] = len(row['kernels']) == 2 and all(k['compile_exit_code'] == 0 for k in row['kernels'])
        results.append(row)
        if row['passed'] and label != 'system_default':
            selected = row
            break
    result = dict(status='passed' if selected else 'failed', phase='clock_jit_toolchain_compile_probe',
                  read_only_source=True, npu_tests_run=False, folder=str(folder),
                  arch='dav-3510', arch_evidence='prior_runtime_generated_compile_command',
                  variants=results, selected_variant=selected['variant'] if selected else None,
                  selected_cplus_include_path=selected['cplus_include_path'] if selected else '',
                  selected_extra_flags=selected['extra_flags'] if selected else [])
    if CXX17_PROBE:
        pair = Path('/usr/include/c++/12/bits/stl_pair.h')
        if pair.is_file():
            lines = pair.read_text(errors='replace').splitlines()
            result['system_pair_error_context'] = ['%d: %s' % (i + 1, lines[i]) for i in range(326, min(333, len(lines)))]
    receipt.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))
    return 0 if selected else 1


if __name__ == '__main__':
    raise SystemExit(main())
