"""先在 180 安装同批次周版本 toolkit/950 ops，验证本地安装和离线编译。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
PKG = Path('/home/c00996840/pkg')
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'
TOOL = Path('/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13')
EXPECTED = {
    'Ascend-cann-toolkit_9.3.0~weekly.20261202.01_linux-aarch64.run': '08745c81b86eef41e73265127454fbc3e71bfb666cbc1aae70f0cbf5146eaf93',
    'Ascend-cann-950-ops_9.3.0~weekly.20261202.01_linux-aarch64.run': '0af9ddc76fe8c3cf52835891f71f0ef042f14d7c29d66e834c6cb31a6d3b17c5'}
NODE_PAYLOAD = globals().get('WEEKLY_NODE_PAYLOAD')
NODE_HOST = globals().get('WEEKLY_NODE_HOST', '141.61.54.180')


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(8388608), b''):
            value.update(chunk)
    return value.hexdigest()


def sdk_roots():
    roots = set()
    for pattern in ('set_env.sh', 'cann*/set_env.sh', 'cann*/*/set_env.sh', 'ascend-toolkit/*/set_env.sh', 'latest/set_env.sh'):
        for path in PKG.glob(pattern):
            parent = path.parent
            if path.is_file() and (parent / 'bin/bisheng').is_file() and (parent / 'lib64/libhcomm.so').is_file():
                roots.add(parent.resolve())
    return roots


def main():
    receipt = ROOT / ('run/scripts/weekly93-install-node-result.json' if NODE_PAYLOAD is not None else 'run/scripts/weekly93-install180-result.json')
    assert not receipt.exists(), 'prior_weekly93_install_requires_inspection'
    prior = NODE_PAYLOAD['prepare'] if NODE_PAYLOAD is not None else json.loads((ROOT / 'run/scripts/weekly93-prepare-result.json').read_text())
    if NODE_PAYLOAD is not None:
        assert NODE_HOST in ('141.61.54.176', '141.61.54.172', '141.61.54.168', '141.61.54.220',
                             '141.61.54.216', '141.61.54.212', '141.61.54.208')
    assert prior['status'] == 'passed' and prior['installation_started'] is False
    assert len(prior['packages']) == 2 and {p['name'] for p in prior['packages']} == set(EXPECTED)
    folder = ROOT / 'run/scripts' / ('weekly93-install180-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    report = dict(status='failed', phase='weekly93_single_host_install', host=NODE_HOST,
        install_parent=str(PKG), installation_started=False, toolkit_installed=False, ops_installed=False,
        npu_tests_run=False, device_kernels_launched=False, log_dir=str(folder), packages=[])
    stage = 'verify_packages_and_destination'
    def checkpoint():
        receipt.write_text(json.dumps(report, indent=2))
    def run(argv, name, timeout=90, configured=False, sdk=None, capture=False):
        if configured:
            libraries = str(TOOL / 'lib') + ':/home/anaconda3/envs/arc-vexa/lib:' + str(sdk / 'lib64')
            libraries += ':/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common'
            argv = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"',
                'weekly93-verify', str(sdk / 'set_env.sh'), 'env', 'LD_LIBRARY_PATH=' + libraries,
                'PYTHONPATH=', 'CPLUS_INCLUDE_PATH=', *map(str, argv)]
        log_path = folder / (name + '.log')
        with log_path.open('xb') as log:
            process = subprocess.Popen(list(map(str, argv)), cwd=folder, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE if capture else log, stderr=log, start_new_session=True)
            report['active_command'] = dict(stage=stage, pid=process.pid, log=str(log_path))
            checkpoint()
            try:
                stdout, _ = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                report['timed_out'] = True
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.communicate(timeout=30)
                except subprocess.TimeoutExpired:
                    report['forced_kill'] = True
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate(timeout=15)
                raise
            if stdout:
                log.write(stdout)
            report.pop('active_command', None)
            assert process.returncode == 0, name + '_exit_' + str(process.returncode)
            return stdout.decode().strip() if capture else None
    profiles = [Path(p) for p in ('/root/.bashrc', '/root/.profile', '/home/c00996840/.bashrc', '/home/c00996840/.profile')]
    before_profiles = {str(p):digest(p) for p in profiles if p.is_file()}
    before_roots = sdk_roots()
    try:
        assert os.geteuid() == 0 and os.uname().machine == 'aarch64'
        assert PKG.is_dir() and not PKG.is_symlink()
        assert shutil.disk_usage(PKG).free >= 32 * 1024 ** 3, 'insufficient_installation_space'
        existing = [path for path in before_roots if path.name.startswith('cann-9.3')]
        reuse = False
        if existing:
            assert NODE_PAYLOAD is not None and len(existing) == 1 and existing[0] == PKG / 'cann-9.3.0', 'existing_target_release_requires_inspection'
            assert all((existing[0] / name).is_file() and digest(existing[0] / name) == sha
                       for name, sha in NODE_PAYLOAD['reference_key_files_sha256'].items()), 'existing_sdk_does_not_match_weekly_release'
            reuse = True
        for row in prior['packages']:
            path = Path(row['path'])
            assert path.parent == PKG / 'installers/cann-9.3.0-weekly.20261202.01'
            assert path.is_file() and not path.is_symlink() and path.stat().st_size == row['bytes']
            assert digest(path) == EXPECTED[row['name']] == row['sha256']
            assert row['integrity_check_exit_code'] == 0
            report['packages'].append(dict(name=row['name'], path=str(path), sha256=row['sha256']))
        toolkit, ops = (next(Path(p['path']) for p in report['packages'] if p['name'] == name) for name in EXPECTED)
        report['install_commands'] = [
            ['bash', str(toolkit), '--full', '--quiet', '--install-path=' + str(PKG)],
            ['bash', str(ops), '--install', '--quiet', '--install-path=' + str(PKG)]]
        if reuse:
            sdk = existing[0]
            report.update(toolkit_installed=True, ops_installed=True, cann_root=str(sdk), reused_matching_installation=True)
        else:
            stage = 'install_toolkit_full'
            report['installation_started'] = True
            checkpoint()
            run(report['install_commands'][0], 'toolkit-install', timeout=1200)
            report['toolkit_installed'] = True
            installed = sdk_roots() - before_roots
            assert len(installed) == 1, 'installed_toolkit_root_not_unique'
            sdk = next(iter(installed))
            assert sdk.is_relative_to(PKG.resolve()), 'installed_root_outside_requested_directory'
            report['cann_root'] = str(sdk)
            checkpoint()
            stage = 'install_950_ops'
            run(report['install_commands'][1], 'ops-install', timeout=1200)
            report['ops_installed'] = True
        checkpoint()
        stage = 'verify_installed_paths_and_metadata'
        required = ['set_env.sh', 'bin/bisheng', 'bin/ld.lld', 'lib64/libascendcl.so', 'lib64/libhcomm.so',
            'lib64/libhccl.so', 'lib64/libopapi.so', 'include/hccl/hccl.h', 'include/hcomm/hcomm_channel.h',
            'aarch64-linux/asc/include/adv_api']
        report['missing_paths'] = [name for name in required if not (sdk / name).exists()]
        assert not report['missing_paths'], 'installed_development_or_runtime_paths_missing'
        versions = []
        seen = set()
        for pattern in ('version.info', 'version.cfg', 'share/info/*/version.info', 'aarch64-linux/share/info/*/version.info'):
            for path in sdk.glob(pattern):
                if not path.is_file() or path.stat().st_size > 65536 or path.resolve() in seen:
                    continue
                seen.add(path.resolve())
                values = [line.strip()[:200] for line in path.read_text(errors='replace').splitlines()
                    if re.match(r'(?i)^(version|package_version|timestamp|compatible_version|release|compiler_version)\s*[:=]', line.strip())]
                if values:
                    versions.append(dict(path=str(path), values=values[:6]))
        report['installed_version_metadata'] = versions[:24]
        assert any('9.3' in text for row in versions for text in row['values']), 'installed_release_metadata_not_found'
        report['key_files_sha256'] = {name:digest(sdk / name) for name in
            ('bin/bisheng', 'lib64/libascendcl.so', 'lib64/libhcomm.so', 'lib64/libhccl.so', 'lib64/libopapi.so', 'include/hcomm/hcomm_channel.h')}
        exports = run(['nm', '-D', '--defined-only', sdk / 'lib64/libhcomm.so'], 'hcomm-exports', capture=True)
        apis = ('HcommChannelGetRemoteMems', 'HcclChannelAcquire', 'HcclChannelGetRemoteMems',
                'HcclCommMemReg', 'HcclRankGraphGetLayers', 'HcclRankGraphGetLinks')
        report['api_exports'] = {name:bool(re.search(r'\b' + name + r'(?:@@?[^\s]+)?$', exports, re.M)) for name in apis}
        stage = 'verify_environment_and_python_import'
        probe = r'''
import ctypes,hashlib,json,os,pathlib,torch,torch_npu
sdk=pathlib.Path(__import__('sys').argv[1]).resolve()
env={key:os.environ.get(key) for key in ('ASCEND_HOME_PATH','ASCEND_OPP_PATH','ASCEND_AICPU_PATH')}
assert env['ASCEND_HOME_PATH'] and pathlib.Path(env['ASCEND_HOME_PATH']).resolve()==sdk, 'wrong_installed_home'
assert env['ASCEND_OPP_PATH'] and pathlib.Path(env['ASCEND_OPP_PATH']).is_dir(), 'missing_installed_opp'
assert pathlib.Path(env['ASCEND_OPP_PATH']).resolve().is_relative_to(sdk), 'wrong_installed_opp'
ctypes.CDLL('libhcomm.so'); ctypes.CDLL('libopapi.so')
libraries={line.split()[-1] for line in pathlib.Path('/proc/self/maps').read_text().splitlines()
    if line.split()[-1].startswith('/') and any(name in line.split()[-1] for name in
       ('libhcomm.so','libhccl.so','libascendcl.so','libruntime.so','libopapi.so'))}
assert libraries and all(pathlib.Path(name).resolve().is_relative_to(sdk) for name in libraries), 'mixed_installed_runtime_libraries'
print(json.dumps(dict(environment=env,torch=torch.__version__,torch_npu=torch_npu.__version__,loaded_libraries=sorted(libraries))))
'''
        imported = run([PYTHON, '-B', '-c', probe, str(sdk)], 'environment-import', timeout=120,
                       configured=True, sdk=sdk, capture=True)
        report['environment_validation'] = json.loads(imported)
        stage = 'offline_clock_kernel_compile'
        source = (ROOT / 'csrc/jit_kernels/clock_align.hpp').read_text()
        compiled = []
        for label, function in [('sync', 'compile_sync'), ('sleep', 'compile_sleep_until')]:
            code = source.split('static auto ' + function + '() {', 1)[1].split('R"(', 1)[1].split(')"', 1)[0]
            input_file = folder / (label + '.asc')
            input_file.write_text(code)
            output_file = folder / (label + '.rel.o')
            run([sdk / 'bin/bisheng', '-O2', '--npu-arch=dav-3510', '--cce-aicore-only',
                 '-mllvm', '-enable-hiipu-vf-loop-unroll', '-mllvm', '-cce-aicore-dcpreload-args=false',
                 '--cce-disable-vf-stack-reserved-ubuf', '-std=c++17', '-I' + str(ROOT / 'deep_gemm/include'),
                 '-I' + str(sdk / 'aarch64-linux/asc/include/adv_api'), input_file, '-o', output_file],
                label + '-compile', timeout=120, configured=True, sdk=sdk)
            assert output_file.is_file() and output_file.stat().st_size > 0
            compiled.append(dict(kernel=label, sha256=digest(output_file)))
        report.update(status='passed', offline_clock_compile_passed=True, compiled_kernels=compiled,
            free_bytes_after=shutil.disk_usage(PKG).free,
            shell_profiles_unchanged=before_profiles == {str(p):digest(p) for p in profiles if p.is_file()})
        assert report['shell_profiles_unchanged'], 'shell_profile_changed_during_install'
    except Exception as exc:
        import traceback
        with (folder / 'failure.log').open('w') as log:
            traceback.print_exc(file=log)
        report.update(status='failed', failed_stage=stage, error_type=type(exc).__name__,
            reason=str(exc)[:180] if isinstance(exc, AssertionError) else 'read_saved_weekly93_install_log')
        errors = []
        for path in folder.glob('*.log'):
            if path.stat().st_size > 16777216:
                continue
            errors.extend(line[:300] for line in path.read_text(errors='replace').splitlines()
                if re.search(r'(?i)error|failed|unsupported|not supported|no such|not found|depend|incompatib|wrong_installed|mixed_installed', line)
                and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I))
        report['error_excerpt'] = list(dict.fromkeys(errors[:3] + errors[-3:]))
    checkpoint()
    if report['status'] == 'passed':
        exported = report
    else:
        exported = {key:report[key] for key in ('status', 'phase', 'failed_stage', 'reason', 'error_type',
            'installation_started', 'toolkit_installed', 'ops_installed', 'cann_root', 'missing_paths',
            'npu_tests_run', 'error_excerpt', 'log_dir') if key in report}
    print(json.dumps(exported))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
