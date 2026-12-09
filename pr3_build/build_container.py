"""构建固定源码的Host wheel并检查依赖链接，不导入deep_gemm或执行设备代码。"""
import importlib.metadata
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import time

stage = Path(STAGE)
source = stage / 'source'
logs = stage / 'logs'
resume = globals().get('RESUME', False)
attempt = globals().get('ATTEMPT', 'initial')
if resume:
    logs = stage / ('logs-resume-' + attempt)
logs.mkdir(exist_ok=False)
deadline = time.monotonic() + 860
environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', MAX_JOBS='2', DG_SKIP_BUILD='0', DG_USE_LOCAL_VERSION='0')
report = dict(source=str(source), build_root=str(stage), revision=REVISION, npu_tests_run=False,
              device_kernel_jit_run=False, deep_gemm_import_run=False, phase='verify_source')


def run(name, argv, seconds=30, cwd=None, data=None, check=True):
    report['last_command'] = name
    remaining = deadline - time.monotonic()
    assert remaining > 0, 'build_stage_deadline_reached'
    try:
        result = subprocess.run(argv, cwd=cwd, env=environment, input=data,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=min(seconds, remaining))
    except subprocess.TimeoutExpired as exc:
        (logs / (name + '.log')).write_bytes((exc.stdout or b'') + (exc.stderr or b''))
        raise
    (logs / (name + '.log')).write_bytes(result.stdout + result.stderr)
    if check and result.returncode:
        report['command_exit_code'] = result.returncode
        raise AssertionError(name + '_failed')
    return result


def git(root, *args):
    return run('git-check', ['git', '-C', str(root), *args]).stdout.decode().strip()


try:
    assert git(source, 'rev-parse', 'HEAD') == REVISION, 'candidate_head_mismatch'
    assert not git(source, 'status', '--porcelain', '--untracked-files=all', '--ignore-submodules=none'), 'candidate_dirty'
    for name, pin in PINS.items():
        assert git(source / 'third-party' / name, 'rev-parse', 'HEAD') == pin, 'candidate_submodule_mismatch'
    toolkit = Path('/usr/local/Ascend/cann-9.3.0')
    assert (toolkit / 'include/hccl/hccl.h').is_file(), 'cann_930_headers_missing'
    site = Path(importlib.metadata.distribution('torch').locate_file(''))
    library_paths = [toolkit / p for p in ('lib64', 'compiler/lib64', 'runtime/lib64',
                     'tools/hcc/aarch64-target-linux-gnu/lib64', 'tools/hcc/lib64')]
    library_paths += [site / 'torch/lib', site / 'torch_npu/lib', Path(sys.base_prefix) / 'lib',
                     Path('/usr/local/Ascend/driver/lib64/driver'), Path('/usr/local/Ascend/driver/lib64/common')]
    inherited = [p for p in environment.get('LD_LIBRARY_PATH', '').split(':')
                 if p and ('/Ascend/' not in p or '/cann-9.3.0/' in p or '/driver/' in p)]
    environment['LD_LIBRARY_PATH'] = ':'.join([str(p) for p in library_paths if p.is_dir()] + inherited)
    environment['ASCEND_HOME_PATH'] = str(toolkit)
    environment['ASCEND_TOOLKIT_HOME'] = str(toolkit)
    environment['CPATH'] = '/usr/include' + (':' + environment['CPATH'] if environment.get('CPATH') else '')
    report['toolkit'] = str(toolkit)
    report['phase'] = 'select_host_compiler'
    probe = b'#include <format>\n#include <string>\nint main(){ auto s=std::format("{}",1); }\n'
    candidates = ['/usr/bin/g++', str(toolkit / 'tools/hcc/bin/aarch64-target-linux-gnu-g++')]
    selected = None
    for index, compiler in enumerate(candidates):
        if Path(compiler).is_file():
            checked = run('format-probe-' + str(index), [compiler, '-std=c++20', '-fsyntax-only', '-x', 'c++', '-'],
                          data=probe, check=False)
            if checked.returncode == 0:
                selected = compiler
                break
    assert selected, 'no_host_compiler_with_cpp20_format'
    environment['CXX'] = selected
    environment['CC'] = selected[:-3] + 'gcc' if selected.endswith('g++') else '/usr/bin/gcc'
    report['compiler'] = selected
    report['compiler_version'] = run('compiler-version', [selected, '--version']).stdout.decode().splitlines()[0]
    report['phase'] = 'isolated_dependencies'
    venv = stage / 'venv'
    if resume:
        assert (venv / 'bin/python').is_file() and (venv / 'pyvenv.cfg').is_file(), 'resume_venv_missing'
        assert not (stage / 'work').exists(), 'resume_already_reached_build_inspect_before_replay'
    else:
        run('create-venv', [sys.executable, '-m', 'venv', '--system-site-packages', str(venv)], seconds=60)
    python = str(venv / 'bin/python')
    environment['PATH'] = str(venv / 'bin') + ':' + environment.get('PATH', '')
    missing = []
    for name, pin in (('tree-sitter', '0.27.0'), ('tree-sitter-cpp', '0.23.4')):
        try:
            importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            missing.append(name + '==' + pin)
    if missing:
        if globals().get('OFFLINE_DIR'):
            offline = Path(OFFLINE_DIR)
            for name, digest in OFFLINE_HASHES.items():
                assert hashlib.sha256((offline / name).read_bytes()).hexdigest() == digest, 'offline_wheel_hash_mismatch'
            run('install-parsers-offline', [python, '-m', 'pip', 'install', '--no-input', '--disable-pip-version-check',
                '--ignore-installed', '--no-deps', '--no-index', '--find-links', str(offline), *missing], seconds=60)
        else:
            run('install-parsers', [python, '-m', 'pip', 'install', '--no-input', '--disable-pip-version-check',
                '--no-deps', '--only-binary=:all:', '--timeout', '20', '--retries', '1',
                '--index-url', 'https://pypi.org/simple', '--trusted-host', 'pypi.org',
                '--trusted-host', 'files.pythonhosted.org', *missing], seconds=150)
    report['venv'] = str(venv)
    report['installed_isolated_dependencies'] = missing
    report['phase'] = 'archive_fixed_sources'
    work = stage / 'work'
    work.mkdir()
    archive = stage / 'main.tar'
    run('archive-main', ['git', '-C', str(source), 'archive', '--format=tar', '--output=' + str(archive), REVISION])
    with tarfile.open(archive) as incoming:
        incoming.extractall(work, filter='data')
    for name, pin in PINS.items():
        archive = stage / (name + '.tar')
        run('archive-' + name, ['git', '-C', str(source / 'third-party' / name), 'archive',
            '--format=tar', '--output=' + str(archive), pin, 'include'])
        target = work / 'third-party' / name
        target.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive) as incoming:
            incoming.extractall(target, filter='data')
    wheels = stage / 'wheels'
    wheels.mkdir()
    report['phase'] = 'build_host_wheel'
    start = time.monotonic()
    run('build', [python, '-B', 'setup.py', 'build', '--build-base', str(stage / 'build'),
        'bdist_wheel', '--dist-dir', str(wheels), '--bdist-dir', str(stage / 'bdist')], seconds=600, cwd=work)
    report['build_seconds'] = round(time.monotonic() - start, 2)
    artifacts = list(wheels.glob('*.whl'))
    assert len(artifacts) == 1, 'missing_or_ambiguous_wheel'
    run('install-wheel', [python, '-m', 'pip', 'install', '--ignore-installed', '--no-deps', '--no-index', str(artifacts[0])], seconds=45)
    report['wheel'] = str(artifacts[0])
    report['phase'] = 'check_native_dependencies'
    metadata = ("import importlib.metadata,json; d=importlib.metadata.distribution('deep_gemm'); "
                "print(json.dumps({'location':str(d.locate_file('deep_gemm')),'version':d.version}))")
    installed = json.loads(run('installed-metadata', [python, '-B', '-c', metadata], cwd=stage).stdout)
    package = Path(installed['location'])
    assert package.is_relative_to(venv), 'wheel_not_installed_in_isolated_venv'
    extensions = list(package.glob('_C*.so'))
    assert len(extensions) == 1, 'native_extension_missing'
    linked = run('ldd', ['ldd', str(extensions[0])], check=False)
    missing_libs = [line.strip() for line in linked.stdout.decode(errors='replace').splitlines() if 'not found' in line]
    report['missing_libraries'] = missing_libs[:8]
    assert linked.returncode == 0 and not missing_libs, 'native_library_dependencies_unresolved'
    run('readelf', ['readelf', '-h', str(extensions[0])])
    assert not git(source, 'status', '--porcelain', '--untracked-files=all', '--ignore-submodules=none'), 'source_changed_during_build'
    # 所有配置局限于任务目录；后续使用显式source此文件，不改登录配置。
    import shlex
    env_script = '# PR3 Host编译环境；不启动设备工作负载\n'
    for name in ('ASCEND_HOME_PATH', 'ASCEND_TOOLKIT_HOME', 'CXX', 'CC', 'CPATH', 'LD_LIBRARY_PATH'):
        env_script += 'export ' + name + '=' + shlex.quote(environment[name]) + '\n'
    env_script += 'export PATH=' + shlex.quote(str(venv / 'bin')) + ':"$PATH"\n'
    (stage / 'env.sh').write_text(env_script, encoding='utf-8')
    report.update(status='passed', phase='host_build_ready', native_extension=str(extensions[0]),
                  source_clean=True, env_script=str(stage / 'env.sh'), package_version=installed['version'])
except Exception as exc:
    report.update(status='failed', error_type=type(exc).__name__,
                  reason=str(exc) if isinstance(exc, AssertionError) else 'inspect_container_logs')
    excerpts = []
    failed_log = logs / (report.get('last_command', '') + '.log')
    for log in [failed_log] if failed_log.is_file() else []:
        for line in log.read_text(errors='replace').splitlines():
            if re.search(r'fatal error:|error:|ModuleNotFoundError:|ImportError:|not found|undefined symbol|cannot find', line):
                excerpts.append(dict(log=log.name, message=line[:260]))
    report['first_errors'] = excerpts[:3]
report['logs'] = str(logs)
receipt = stage / ('result-resume-' + attempt + '.json' if resume else 'result.json')
report['saved_report'] = str(receipt)
receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')
print('PR3_BUILD_JSON=' + json.dumps(report), flush=True)
raise SystemExit(0 if report['status'] == 'passed' else 1)
