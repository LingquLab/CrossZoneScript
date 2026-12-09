"""在143宿主准备可追踪离线依赖和已有开发包头文件；不安装系统包。"""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
import time
import zipfile

root = Path('/home/c00996840/ai/DeepGEMM-Ascend/deployments') / ('pr3-host-dependencies-' + RUN_ID)
root.mkdir(exist_ok=False)
wheels = root / 'wheelhouse'
wheels.mkdir()
logs = root / 'logs'
logs.mkdir()
deadline = time.monotonic() + 660
report = dict(host=HOST, root=str(root), execution_context='host', npu_tests_run=False,
              system_packages_installed=False, container_commands_run=False, phase='download_cpu_torch')


def run(name, argv, seconds=30):
    report['last_command'] = name
    try:
        result = subprocess.run(argv, capture_output=True, timeout=min(seconds, max(1, deadline - time.monotonic())))
    except subprocess.TimeoutExpired as exc:
        (logs / (name + '.log')).write_bytes((exc.stdout or b'') + (exc.stderr or b''))
        raise
    (logs / (name + '.log')).write_bytes(result.stdout + result.stderr)
    report['last_command_exit_code'] = result.returncode
    assert result.returncode == 0, name + '_failed_read_saved_log'
    return result.stdout


try:
    base = ['/usr/bin/python3', '-m', 'pip', 'download', '--disable-pip-version-check', '--no-input',
            '--only-binary=:all:', '--timeout', '25', '--retries', '1', '--proxy', 'http://141.1.209.5:9999',
            '--trusted-host', 'pypi.org', '--trusted-host', 'files.pythonhosted.org',
            '--trusted-host', 'download.pytorch.org', '--trusted-host', 'download-r2.pytorch.org', '--dest', str(wheels)]
    run('download-cpu-torch', base + ['--no-deps', '--index-url', 'https://download.pytorch.org/whl/cpu',
                                    'torch==2.10.0+cpu'], seconds=260)
    report['phase'] = 'resolve_host_dependency_wheels'
    specs = ['torch==2.10.0+cpu', 'torch-npu==2.10.0.post7', 'tilelang==0.1.16',
             'numpy==1.26.4', 'pybind11==3.1.0', 'setuptools==80.10.2', 'wheel==0.48.0',
             'ninja==1.13.2', 'tree-sitter==0.27.0', 'tree-sitter-cpp==0.23.4', 'pip==25.3']
    run('download-dependencies', base + ['--index-url', 'https://pypi.org/simple', '--find-links', str(wheels), *specs], seconds=330)
    report['specifications'] = specs
    tilelang = list(wheels.glob('tilelang-0.1.16-*.whl'))
    assert len(tilelang) == 1, 'tilelang_wheel_missing'
    with zipfile.ZipFile(tilelang[0]) as archive:
        assert 'tilelang/ascend/__init__.py' in archive.namelist(), 'required_tilelang_ascend_namespace_missing'
    report['phase'] = 'export_existing_host_development_headers'
    packages = ['elfutils-devel', 'elfutils-libelf-devel', 'python3-devel']
    nevras = run('header-package-versions', ['rpm', '-q', *packages]).decode().splitlines()
    files = run('header-file-list', ['rpm', '-ql', *packages]).decode().splitlines()
    selected = []
    for name in sorted(set(files)):
        path = Path(name)
        if not name.startswith('/usr/include/') or not path.is_file():
            continue
        assert str(path.resolve()).startswith('/usr/include/'), 'header_symlink_outside_system_include'
        data = path.read_bytes()
        selected.append(dict(path=name[1:], sha256=hashlib.sha256(data).hexdigest(), size=len(data)))
    assert any(row['path'].endswith('/Python.h') for row in selected), 'python_development_headers_missing'
    assert any(row['path'].endswith('/elfutils/libdwfl.h') for row in selected), 'elfutils_development_headers_missing'
    headers = root / 'host-development-headers.tar.gz'
    with tarfile.open(headers, 'w:gz') as archive:
        for row in selected:
            data = Path('/' + row['path']).read_bytes()
            assert hashlib.sha256(data).hexdigest() == row['sha256'], 'header_changed_during_pack'
            item = tarfile.TarInfo(row['path'])
            item.size = len(data)
            item.mode = 0o644
            archive.addfile(item, io.BytesIO(data))
        metadata = json.dumps(dict(source_host=HOST, packages=nevras, files=selected), indent=2).encode()
        item = tarfile.TarInfo('metadata/headers.json')
        item.size = len(metadata)
        item.mode = 0o644
        archive.addfile(item, io.BytesIO(metadata))
    artifacts = []
    for file in sorted(wheels.glob('*.whl')) + [headers]:
        artifacts.append(dict(path=str(file), name=file.name, size=file.stat().st_size,
                              sha256=hashlib.sha256(file.read_bytes()).hexdigest()))
    report.update(status='passed', phase='host_dependency_cache_ready', artifacts=artifacts,
                  header_packages=nevras, header_count=len(selected), tilelang_ascend_namespace_present=True,
                  proxy_scope='command-local; fixed sources retained; no global proxy changes')
except Exception as exc:
    report.update(status='failed', error_type=type(exc).__name__,
                  reason=str(exc) if isinstance(exc, AssertionError) else 'inspect_task_local_download_log')
    log = logs / (report.get('last_command', '') + '.log')
    if log.is_file():
        # 仅导出不含URL的常见包解析错误，不输出代理/认证信息。
        lines = [line[:240] for line in log.read_text(errors='replace').splitlines()
                 if line.startswith('ERROR:') and not any(word in line.lower() for word in ('http', 'proxy', 'token', 'password'))]
        report['first_errors'] = lines[:2]
report['saved_report'] = str(root / 'result.json')
(root / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report))
raise SystemExit(0 if report['status'] == 'passed' else 1)
