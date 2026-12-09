"""宿主私有依赖、Host wheel编译与静态链接核验；不执行任何设备测试。"""
from email.parser import Parser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import zipfile

stage = Path(STAGE)
resume = globals().get('RESUME_MODE', False)
attempt = globals().get('ATTEMPT', 'initial')
logs = stage / ('logs-resume-' + attempt if resume else 'logs')
logs.mkdir(exist_ok=False)
source = Path('/home/c00996840/ai/DeepGEMM-Ascend/deployments/pr3-84048d5e3053/source')
report = dict(host=HOST, execution_context='host', build_root=str(stage), source=str(source), revision=REVISION,
    npu_tests_run=False, device_kernel_jit_run=False, deep_gemm_import_run=False,
    system_packages_installed=False, container_commands_run=False, phase='verify_inputs')
environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', MAX_JOBS='2',
                   DG_SKIP_BUILD='0', DG_USE_LOCAL_VERSION='0')
for name in ('PYTHONPATH', 'PYTHONHOME', 'PIP_TARGET', 'PIP_PREFIX', 'PIP_USER'):
    environment.pop(name, None)
environment['PIP_CONFIG_FILE'] = os.devnull
deadline = time.monotonic() + 920


def interrupt(*_):
    raise InterruptedError('task_interrupted')


signal.signal(signal.SIGTERM, interrupt)
signal.signal(signal.SIGINT, interrupt)
signal.signal(signal.SIGHUP, interrupt)


def run(name, argv, seconds=30, cwd=None, data=None, check=True, env=None):
    report['last_command'] = name
    remaining = min(seconds, deadline - time.monotonic())
    assert remaining > 0, 'host_build_deadline_reached'
    process = subprocess.Popen(argv, stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd, env=env or environment, start_new_session=True)
    try:
        out, err = process.communicate(data, timeout=remaining)
    except BaseException:
        # 只收尾本命令新建的进程组，避免超时后遗留编译器；不查杀外部进程。
        try:
            os.killpg(process.pid, signal.SIGTERM)
            out, err = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            out, err = process.communicate(timeout=5)
        except ProcessLookupError:
            out, err = process.communicate(timeout=5)
        (logs / (name + '.log')).write_bytes(out + err)
        report['own_helper_group_terminated'] = True
        raise
    (logs / (name + '.log')).write_bytes(out + err)
    if check and process.returncode:
        report['command_exit_code'] = process.returncode
        raise AssertionError(name + '_failed')
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


def git(path, *args):
    return run('git-input-check', ['git', '-C', str(path), *args]).stdout.decode().strip()


def extract_regular(archive, destination):
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as incoming:
        for member in incoming:
            name = PurePosixPath(member.name)
            assert not name.is_absolute() and '..' not in name.parts, 'unsafe_archive_path'
            target = destination.joinpath(*name.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                assert member.isfile(), 'unexpected_archive_member'
                target.parent.mkdir(parents=True, exist_ok=True)
                with incoming.extractfile(member) as read, target.open('xb') as write:
                    shutil.copyfileobj(read, write)
                target.chmod(member.mode & 0o777)


def verify_archive(archive, destination):
    with tarfile.open(archive) as incoming:
        for member in incoming:
            if member.isdir():
                continue
            name = PurePosixPath(member.name)
            assert member.isfile() and not name.is_absolute() and '..' not in name.parts
            target = destination.joinpath(*name.parts)
            assert target.is_file() and not target.is_symlink()
            assert hashlib.sha256(target.read_bytes()).digest() == hashlib.sha256(incoming.extractfile(member).read()).digest(), 'resume_source_archive_mismatch'


try:
    owner = json.loads((stage / 'owner.json').read_text())
    assert owner == {'task': 'pr3-host-build-84048d5e3053', 'npu_tests_run': False}, 'task_owner_mismatch'
    if resume:
        prior = json.loads((stage / 'result.json').read_text())
        assert prior['status'] == 'failed' and prior['phase'] == 'build_host_wheel'
        assert 'ASCEND_OPP_PATH environment variable is not set' in (stage / 'logs/build.log').read_text(errors='replace')
        assert not list((stage / 'wheels').glob('*.whl')), 'host_wheel_already_present_inspect_before_replay'
        active = []
        for process in Path('/proc').iterdir():
            if not process.name.isdigit() or int(process.name) == os.getpid():
                continue
            try:
                raw = (process / 'cmdline').read_bytes()
                executable = raw.split(b'\0')[0]
                name = Path(os.fsdecode(executable)).name
            except OSError:
                continue
            if str(stage).encode() in raw and (executable.startswith(str(stage / 'venv').encode()) or name in ('ninja', 'cc1plus', 'aarch64-target-linux-gnu-g++')):
                active.append(process.name)
        assert not active, 'existing_task_helper_still_active'
    assert sys.version_info[:2] == (3, 11), 'host_python_must_be_311'
    assert stage.absolute() == stage.resolve() and source.absolute() == source.resolve(), 'unsafe_task_path'
    assert git(source, 'rev-parse', 'HEAD') == REVISION, 'fixed_source_head_mismatch'
    assert not git(source, 'status', '--porcelain', '--untracked-files=all', '--ignore-submodules=none'), 'source_dirty'
    for name, pin in PINS.items():
        assert git(source / 'third-party' / name, 'rev-parse', 'HEAD') == pin
    for item in ARTIFACTS:
        path = stage / ('wheelhouse' if item['name'].endswith('.whl') else '') / item['name']
        assert path.stat().st_size == item['size'] and hashlib.sha256(path.read_bytes()).hexdigest() == item['sha256'], 'artifact_transfer_mismatch'
    report['phase'] = 'prepare_private_headers'
    sysroot = stage / 'sysroot'
    if not resume:
        extract_regular(stage / 'host-development-headers.tar.gz', sysroot)
    header_manifest = json.loads((sysroot / 'metadata/headers.json').read_text())
    for item in header_manifest['files']:
        assert hashlib.sha256((sysroot / item['path']).read_bytes()).hexdigest() == item['sha256'], 'private_header_hash_mismatch'
    report['header_packages'] = header_manifest['packages']
    report['phase'] = 'create_private_python_environment'
    venv = stage / 'venv'
    if not resume:
        run('create-venv', [sys.executable, '-m', 'venv', '--without-pip', str(venv)], seconds=60)
    else:
        assert (venv / 'pyvenv.cfg').is_file() and (venv / 'bin/python').is_file()
    python = str(venv / 'bin/python')
    wheelhouse = stage / 'wheelhouse'
    pip_wheel = next(wheelhouse.glob('pip-25.3-*.whl'))
    bootstrap = dict(environment, PYTHONPATH=str(pip_wheel))
    if not resume:
        run('bootstrap-private-pip', [python, '-m', 'pip', 'install', '--no-index', '--no-deps', str(pip_wheel)], env=bootstrap, seconds=45)
    requirements = []
    versions = {}
    for item in ARTIFACTS:
        if not item['name'].endswith('.whl'):
            continue
        with zipfile.ZipFile(wheelhouse / item['name']) as wheel:
            member = next(n for n in wheel.namelist() if n.endswith('.dist-info/METADATA'))
            metadata = Parser().parsestr(wheel.read(member).decode())
        requirements.append(metadata['Name'] + '==' + metadata['Version'] + ' --hash=sha256:' + item['sha256'])
        versions[metadata['Name']] = metadata['Version']
    lock = stage / 'requirements.lock'
    expected_lock = '\n'.join(sorted(requirements)) + '\n'
    if resume:
        assert lock.read_text(encoding='utf-8') == expected_lock, 'resume_dependency_lock_changed'
    else:
        lock.write_text(expected_lock, encoding='utf-8')
    report['phase'] = 'install_verified_offline_dependencies'
    if not resume:
        run('install-dependencies', [python, '-m', 'pip', 'install', '--no-input', '--disable-pip-version-check',
            '--no-index', '--find-links', str(wheelhouse), '--require-hashes', '-r', str(lock)], seconds=180)
    run('pip-check', [python, '-m', 'pip', 'check'])
    report['venv'] = str(venv)
    report['dependency_versions'] = versions
    toolkit = Path('/usr/local/Ascend/cann-9.3.0')
    assert (toolkit / 'include/hccl/hccl.h').is_file(), 'cann_930_headers_missing'
    report['phase'] = 'load_vendor_cann_environment'
    allowed = ['PATH', 'LD_LIBRARY_PATH', 'PYTHONPATH', 'ASCEND_HOME_PATH', 'ASCEND_TOOLKIT_HOME',
               'ASCEND_OPP_PATH', 'ASCEND_AICPU_PATH', 'ASCEND_COMPILER_PATH', 'TBE_IMPL_PATH',
               'TOOLCHAIN_HOME', 'CMAKE_PREFIX_PATH', 'ASCEND_CUSTOM_OPP_PATH']
    probe = 'import os,json;print(json.dumps({k:os.environ[k] for k in ' + repr(allowed) + ' if k in os.environ}))'
    clear = 'unset ASCEND_HOME_PATH ASCEND_TOOLKIT_HOME ASCEND_OPP_PATH ASCEND_AICPU_PATH ASCEND_COMPILER_PATH TBE_IMPL_PATH TOOLCHAIN_HOME; '
    command = clear + 'source ' + shlex.quote(str(toolkit / 'set_env.sh')) + ' >/dev/null 2>&1 && exec /usr/bin/python3 -B -c ' + shlex.quote(probe)
    loaded = json.loads(run('load-cann-environment', ['bash', '--noprofile', '--norc', '-c', command]).stdout)
    environment.update(loaded)
    assert environment.get('ASCEND_OPP_PATH') and Path(environment['ASCEND_OPP_PATH']).is_dir(), 'vendor_cann_opp_directory_missing'
    report['ascend_opp_path'] = environment['ASCEND_OPP_PATH']
    report['ascend_opp_realpath'] = str(Path(environment['ASCEND_OPP_PATH']).resolve())
    report['cann_environment_script'] = str(toolkit / 'set_env.sh')
    package_root = Path(run('python-site', [python, '-B', '-c', 'import sysconfig;print(sysconfig.get_paths()["purelib"])']).stdout.decode().strip())
    library_paths = [toolkit / name for name in ('lib64', 'compiler/lib64', 'runtime/lib64',
        'tools/hcc/aarch64-target-linux-gnu/lib64', 'tools/hcc/lib64')]
    library_paths += [package_root / 'torch/lib', package_root / 'torch_npu/lib',
                     Path('/usr/local/Ascend/driver/lib64/driver'), Path('/usr/local/Ascend/driver/lib64/common')]
    old_library_paths = [value for value in environment.get('LD_LIBRARY_PATH', '').split(':') if value and
                         ('/Ascend/' not in value or '/cann-9.3.0/' in value or '/driver/' in value)]
    environment['LD_LIBRARY_PATH'] = ':'.join([str(path) for path in library_paths if path.is_dir()] + old_library_paths)
    environment['ASCEND_HOME_PATH'] = environment['ASCEND_TOOLKIT_HOME'] = str(toolkit)
    environment['CPATH'] = ':'.join(map(str, [sysroot / 'usr/include', sysroot / 'usr/include/python3.11', Path('/usr/include')]))
    environment['PATH'] = str(venv / 'bin') + ':' + environment.get('PATH', '')
    report['phase'] = 'select_host_compiler'
    compiler = str(toolkit / 'tools/hcc/bin/aarch64-target-linux-gnu-g++')
    assert Path(compiler).is_file(), 'cann_host_compiler_missing'
    run('cpp20-format-check', [compiler, '-std=c++20', '-fsyntax-only', '-x', 'c++', '-'],
        data=b'#include <format>\nint main(){ auto s=std::format("{}",1); }\n')
    environment['CXX'] = compiler
    environment['CC'] = compiler[:-3] + 'gcc'
    report['compiler'] = compiler
    report['compiler_version'] = run('compiler-version', [compiler, '--version']).stdout.decode().splitlines()[0]
    report['toolkit'] = str(toolkit)
    report['phase'] = 'archive_fixed_sources'
    work = stage / 'work'
    archive = stage / 'main.tar'
    if resume:
        verify_archive(archive, work)
    else:
        run('archive-main', ['git', '-C', str(source), 'archive', '--format=tar', '--output=' + str(archive), REVISION])
        extract_regular(archive, work)
    for name, pin in PINS.items():
        archive = stage / (name + '.tar')
        if resume:
            verify_archive(archive, work / 'third-party' / name)
        else:
            run('archive-' + name, ['git', '-C', str(source / 'third-party' / name), 'archive', '--format=tar',
                '--output=' + str(archive), pin, 'include'])
            extract_regular(archive, work / 'third-party' / name)
    report['phase'] = 'build_host_wheel'
    wheels = stage / 'wheels'
    if resume:
        assert wheels.is_dir() and not list(wheels.iterdir())
    else:
        wheels.mkdir()
    started = time.monotonic()
    run('build', [python, '-B', 'setup.py', 'build', '--build-base', str(stage / 'build'),
        'bdist_wheel', '--dist-dir', str(wheels), '--bdist-dir', str(stage / 'bdist')], cwd=work, seconds=600)
    report['build_seconds'] = round(time.monotonic() - started, 2)
    artifacts = list(wheels.glob('*.whl'))
    assert len(artifacts) == 1, 'host_wheel_missing_or_ambiguous'
    run('install-host-wheel', [python, '-m', 'pip', 'install', '--no-deps', '--no-index', str(artifacts[0])])
    run('installed-pip-check', [python, '-m', 'pip', 'check'])
    report['phase'] = 'check_native_link_dependencies'
    extensions = list((package_root / 'deep_gemm').glob('_C*.so'))
    assert len(extensions) == 1, 'native_extension_missing'
    linked = run('ldd', ['ldd', str(extensions[0])], check=False)
    missing = [line.strip() for line in linked.stdout.decode(errors='replace').splitlines() if 'not found' in line]
    report['missing_libraries'] = missing[:8]
    assert linked.returncode == 0 and not missing, 'unresolved_host_native_dependencies'
    run('readelf', ['readelf', '-h', str(extensions[0])])
    assert not git(source, 'status', '--porcelain', '--untracked-files=all', '--ignore-submodules=none'), 'source_changed'
    env_script = '# PR3宿主独立环境；不启动设备测试\n'
    env_script += 'unset ASCEND_HOME_PATH ASCEND_TOOLKIT_HOME ASCEND_OPP_PATH ASCEND_AICPU_PATH ASCEND_COMPILER_PATH TBE_IMPL_PATH TOOLCHAIN_HOME\n'
    env_script += 'source ' + shlex.quote(str(toolkit / 'set_env.sh')) + '\n'
    for name in ('ASCEND_HOME_PATH', 'ASCEND_TOOLKIT_HOME', 'ASCEND_OPP_PATH', 'ASCEND_AICPU_PATH', 'CXX', 'CC', 'CPATH', 'LD_LIBRARY_PATH'):
        if name in environment:
            env_script += 'export ' + name + '=' + shlex.quote(environment[name]) + '\n'
    env_script += 'export PATH=' + shlex.quote(str(venv / 'bin')) + ':"$PATH"\n'
    (stage / 'env.sh').write_text(env_script, encoding='utf-8')
    report.update(status='passed', phase='host_build_ready', wheel=str(artifacts[0]), native_extension=str(extensions[0]),
        source_clean=True, requirements_lock=str(lock), env_script=str(stage / 'env.sh'), pip_check_passed=True)
except Exception as exc:
    report.update(status='failed', error_type=type(exc).__name__,
                  reason=str(exc) if isinstance(exc, AssertionError) else 'inspect_host_stage_logs')
    failed_log = logs / (report.get('last_command', '') + '.log')
    report['first_errors'] = [line[:280] for line in failed_log.read_text(errors='replace').splitlines()
        if re.search(r'fatal error:|error:|ModuleNotFoundError:|ImportError:|RuntimeError:|Exception:|not found|undefined symbol|cannot find|ERROR:', line)][:3] if failed_log.is_file() else []
report['logs'] = str(logs)
receipt = stage / ('result-resume-' + attempt + '.json' if resume else 'result.json')
report['saved_report'] = str(receipt)
receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report))
raise SystemExit(0 if report['status'] == 'passed' else 1)
