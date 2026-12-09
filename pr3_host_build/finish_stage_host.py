"""仅补齐143号已编译wheel的依赖并完成链接验收，不重编、不执行设备代码。"""
from email.parser import Parser
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import time
import zipfile

stage = Path(STAGE)
logs = stage / ('logs-dependencies-' + ATTEMPT)
logs.mkdir(exist_ok=False)
report = dict(host='141.61.94.143', execution_context='host', build_root=str(stage), npu_tests_run=False,
    host_compile_reused=True, device_kernel_jit_run=False, deep_gemm_import_run=False,
    system_packages_installed=False, container_commands_run=False, phase='verify_completed_host_build')
environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
environment.pop('PYTHONPATH', None)
environment.pop('PYTHONHOME', None)
for name in ('PIP_TARGET', 'PIP_PREFIX', 'PIP_USER'):
    environment.pop(name, None)
environment['PIP_CONFIG_FILE'] = os.devnull
deadline = time.monotonic() + 300


def interrupted(*_):
    raise InterruptedError('task_interrupted')


for event in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(event, interrupted)


def run(name, argv, seconds=30, env=None):
    report['last_command'] = name
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         env=env or environment, start_new_session=True)
    try:
        out, err = p.communicate(timeout=min(seconds, max(1, deadline - time.monotonic())))
    except BaseException:
        try:
            os.killpg(p.pid, signal.SIGTERM)
            out, err = p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            out, err = p.communicate(timeout=5)
        except ProcessLookupError:
            out, err = p.communicate(timeout=5)
        (logs / (name + '.log')).write_bytes(out + err)
        raise
    (logs / (name + '.log')).write_bytes(out + err)
    report['command_exit_code'] = p.returncode
    assert p.returncode == 0, name + '_failed'
    return out


try:
    assert json.loads((stage / 'owner.json').read_text()) == {'task': 'pr3-host-build-84048d5e3053', 'npu_tests_run': False}
    previous = json.loads((stage / PREVIOUS_RECEIPT).read_text())
    assert previous['reason'] == 'installed-pip-check_failed' and previous['last_command'] == 'installed-pip-check'
    assert stage.resolve() == stage.absolute()
    active = []
    for process in Path('/proc').iterdir():
        if not process.name.isdigit() or int(process.name) == os.getpid():
            continue
        try:
            raw = (process / 'cmdline').read_bytes()
            executable = raw.split(b'\0')[0]
        except OSError:
            continue
        if executable.startswith(str(stage / 'venv').encode()):
            active.append(process.name)
    assert not active, 'existing_private_environment_process_active'
    for item in ARTIFACTS:
        path = stage / 'wheelhouse' / item['name']
        if not path.is_file():
            path = stage / EXTRA_DIRECTORY / 'wheelhouse' / item['name']
        if not item['name'].endswith('.whl'):
            path = stage / item['name']
        assert path.stat().st_size == item['size'] and hashlib.sha256(path.read_bytes()).hexdigest() == item['sha256']
    wheels = list((stage / 'wheels').glob('*.whl'))
    assert len(wheels) == 1, 'completed_host_wheel_missing'
    report['wheel'] = str(wheels[0])
    report['wheel_sha256'] = hashlib.sha256(wheels[0].read_bytes()).hexdigest()
    python = str(stage / 'venv/bin/python')
    toolkit = Path('/usr/local/Ascend/cann-9.3.0')
    allowed = ['PATH', 'LD_LIBRARY_PATH', 'PYTHONPATH', 'ASCEND_HOME_PATH', 'ASCEND_TOOLKIT_HOME',
               'ASCEND_OPP_PATH', 'ASCEND_AICPU_PATH', 'ASCEND_COMPILER_PATH', 'TBE_IMPL_PATH', 'TOOLCHAIN_HOME']
    probe = 'import os,json;print(json.dumps({k:os.environ[k] for k in ' + repr(allowed) + ' if k in os.environ}))'
    shell = 'unset ASCEND_HOME_PATH ASCEND_TOOLKIT_HOME ASCEND_OPP_PATH ASCEND_AICPU_PATH; source ' + shlex.quote(str(toolkit / 'set_env.sh')) + ' >/dev/null 2>&1 && exec /usr/bin/python3 -B -c ' + shlex.quote(probe)
    environment.update(json.loads(run('load-cann-environment', ['bash', '--noprofile', '--norc', '-c', shell])))
    assert Path(environment['ASCEND_OPP_PATH']).is_dir()
    requirements = []
    for item in ARTIFACTS:
        if not item['name'].endswith('.whl'):
            continue
        file = stage / 'wheelhouse' / item['name']
        if not file.is_file():
            file = stage / EXTRA_DIRECTORY / 'wheelhouse' / item['name']
        with zipfile.ZipFile(file) as wheel:
            member = next(name for name in wheel.namelist() if name.endswith('.dist-info/METADATA'))
            metadata = Parser().parsestr(wheel.read(member).decode())
        requirements.append(metadata['Name'] + '==' + metadata['Version'] + ' --hash=sha256:' + item['sha256'])
    lock = stage / ('requirements-cann-' + ATTEMPT + '.lock')
    lock.write_text('\n'.join(sorted(requirements)) + '\n', encoding='utf-8')
    report['phase'] = 'complete_private_cann_python_dependencies'
    install_environment = dict(environment)
    install_environment.pop('PYTHONPATH', None)
    run('install-cann-dependencies', [python, '-m', 'pip', 'install', '--no-index', '--require-hashes',
        '--find-links', str(stage / 'wheelhouse'), '--find-links', str(stage / EXTRA_DIRECTORY / 'wheelhouse'),
        '-r', str(lock)], seconds=180, env=install_environment)
    run('pip-check-with-cann', [python, '-m', 'pip', 'check'])
    report['phase'] = 'verify_existing_host_native_link'
    query = "import importlib.metadata as m,json;d=m.distribution('deep_gemm');print(json.dumps({'version':d.version,'path':str(d.locate_file('deep_gemm'))}))"
    metadata = json.loads(run('installed-native-location', [python, '-B', '-c', query]))
    package = Path(metadata['path'])
    assert os.path.commonpath([str(package.resolve()), str((stage / 'venv').resolve())]) == str((stage / 'venv').resolve())
    native = list(package.glob('_C*.so'))
    assert len(native) == 1
    paths = [str(toolkit / 'tools/hcc/aarch64-target-linux-gnu/lib64'), str(toolkit / 'lib64'),
             str(package.parent / 'torch/lib'), str(package.parent / 'torch_npu/lib')]
    environment['LD_LIBRARY_PATH'] = ':'.join(paths + [environment.get('LD_LIBRARY_PATH', '')])
    linked = run('ldd', ['ldd', str(native[0])]).decode(errors='replace')
    missing = [line.strip() for line in linked.splitlines() if 'not found' in line]
    report['missing_libraries'] = missing[:8]
    assert not missing, 'native_link_dependencies_unresolved'
    run('readelf', ['readelf', '-h', str(native[0])])
    source = Path(previous['source'])
    assert run('source-head', ['git', '-C', str(source), 'rev-parse', 'HEAD']).decode().strip() == previous['revision']
    assert not run('source-clean', ['git', '-C', str(source), 'status', '--porcelain', '--ignore-submodules=none']).strip()
    env_path = stage / 'env.sh'
    assert not env_path.exists(), 'existing_env_script_preserved'
    script = '# PR3宿主环境；仅显式加载，不启动设备测试\n'
    script += 'unset ASCEND_HOME_PATH ASCEND_TOOLKIT_HOME ASCEND_OPP_PATH ASCEND_AICPU_PATH\nsource ' + shlex.quote(str(toolkit / 'set_env.sh')) + '\n'
    for name in ('ASCEND_OPP_PATH', 'ASCEND_HOME_PATH', 'ASCEND_TOOLKIT_HOME', 'LD_LIBRARY_PATH'):
        if name in environment:
            script += 'export ' + name + '=' + shlex.quote(environment[name]) + '\n'
    script += 'export PATH=' + shlex.quote(str(stage / 'venv/bin')) + ':"$PATH"\n'
    script += 'export CXX=' + shlex.quote(previous['compiler']) + '\n'
    script += 'export CC=' + shlex.quote(previous['compiler'][:-3] + 'gcc') + '\n'
    script += 'export CPATH=' + shlex.quote(str(stage / 'sysroot/usr/include') + ':' + str(stage / 'sysroot/usr/include/python3.11') + ':/usr/include') + '\n'
    env_path.write_text(script, encoding='utf-8')
    report.update(status='passed', phase='host_build_ready', revision=previous['revision'], source=str(source), source_clean=True,
        native_extension=str(native[0]), venv=str(stage / 'venv'), requirements_lock=str(lock), env_script=str(env_path),
        pip_check_passed=True, compiler=previous['compiler'], compiler_version=previous['compiler_version'],
        cann_environment_script=str(toolkit / 'set_env.sh'), ascend_opp_path=environment['ASCEND_OPP_PATH'])
except Exception as exc:
    report.update(status='failed', error_type=type(exc).__name__,
                  reason=str(exc) if isinstance(exc, AssertionError) else 'inspect_completion_logs')
    log = logs / (report.get('last_command', '') + '.log')
    report['first_errors'] = [line[:280] for line in log.read_text(errors='replace').splitlines()
        if re.search(r'Error:|Exception:|ERROR:|not found|which is not installed|requires ', line)][:8] if log.is_file() else []
report['logs'] = str(logs)
report['saved_report'] = str(stage / ('result-dependencies-' + ATTEMPT + '.json'))
Path(report['saved_report']).write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report))
raise SystemExit(0 if report['status'] == 'passed' else 1)
