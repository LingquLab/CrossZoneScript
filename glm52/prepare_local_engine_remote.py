# Copyright (c) 2026 TileXR Project.
# Stage local engine source, verified acceleration wheels and build tools without launching NPU work.
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import ssl
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
ENV = ROOT / 'env'
args = json.loads(sys.argv[1])
assert json.loads((ROOT / 'mirror-framework-1.json').read_text())['status'] == 'LOCAL_FRAMEWORK_INSTALLED'
receipt = ROOT / 'engine-prepare-1-receipt.json'
assert not receipt.exists(), 'inspect previous engine preparation before replay'
receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time()}))
report = {'status': 'FAIL', 'phase': 'check-direct-model-route', 'kernel_launch_requested': False, 'artifacts': []}
statefile = ROOT / 'engine-prepare-1.json'
def save():
    statefile.write_text(json.dumps(report))
def file_hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for data in iter(lambda:handle.read(8388608), b''):
            digest.update(data)
    return digest.hexdigest()
try:
    probe = {'proxy_used': False, 'requested_range_bytes': 1048576, 'tls_verification': False}
    try:
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
        started = time.monotonic()
        request = urllib.request.Request(args['model_probe_url'], headers={'Range': 'bytes=0-1048575'})
        with direct.open(request, timeout=15) as response:
            body = response.read(1048577)
            probe.update({'http_status': response.status, 'content_range': response.headers.get('Content-Range'), 'bytes_read': len(body), 'read_sha256': hashlib.sha256(body).hexdigest(), 'seconds': round(time.monotonic() - started, 3)})
    except Exception as error:
        probe.update({'error_class': type(error).__name__, 'http_status': getattr(error, 'code', None), 'reason_class': type(getattr(error, 'reason', error)).__name__})
    report['direct_model_route'] = probe
    save()
    proxy = 'http://proxyuk.huawei.com:8080'
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({'http': proxy, 'https': proxy}), urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
    for entry in args['artifacts']['native']:
        assert entry['url'].startswith('https://mirrors.huaweicloud.com/ascend/repos/pypi/')
        target = ROOT / entry['path']
        assert target.parent == ROOT / 'packages'
        target.parent.mkdir(exist_ok=True)
        report['phase'] = 'download-' + target.name.split('-')[0]
        save()
        if target.exists():
            assert target.stat().st_size == entry['bytes'] and file_hash(target) == entry['sha256']
        else:
            temporary = target.with_name(target.name + '.engine-1.partial')
            digest = hashlib.sha256()
            count = 0
            deadline = time.monotonic() + 900
            with opener.open(entry['url'], timeout=45) as response, temporary.open('xb') as handle:
                while count <= entry['bytes']:
                    assert time.monotonic() < deadline
                    chunk = response.read(min(1048576, entry['bytes'] + 1 - count))
                    if not chunk:
                        break
                    count += len(chunk)
                    handle.write(chunk)
                    digest.update(chunk)
            assert count == entry['bytes'] and digest.hexdigest() == entry['sha256']
            temporary.replace(target)
        report['artifacts'].append({'path': entry['path'], 'bytes': entry['bytes'], 'sha256': entry['sha256'], 'verified': True})
        save()
    report['phase'] = 'extract-local-vllm-source'
    save()
    source = args['artifacts']['source']
    archive = ROOT / source['path']
    assert archive.stat().st_size == source['bytes'] and file_hash(archive) == source['sha256']
    prefix = 'vllm-ced6857afa0ea7b2e3f0846a62e1394e90f15607'
    destination = ROOT / 'sources' / prefix
    temporary = destination.with_name(destination.name + '.extract-1.partial')
    assert not destination.exists() and not temporary.exists()
    with tarfile.open(archive, 'r:gz') as incoming:
        members = incoming.getmembers()
        assert len(members) < 30000 and sum(m.size for m in members) < 1073741824
        for member in members:
            path = PurePosixPath(member.name)
            assert not path.is_absolute() and '..' not in path.parts and path.parts[0] == prefix
            assert member.isfile() or member.isdir() or ((member.issym() or member.islnk()) and path.parts[1:3] == ('.claude', 'skills'))
        temporary.mkdir()
        count = 0
        for member in members:
            path = PurePosixPath(member.name)
            if member.issym() or member.islnk():
                continue
            target = temporary.joinpath(*path.parts[1:])
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with incoming.extractfile(member) as source_file, target.open('xb') as target_file:
                    for chunk in iter(lambda:source_file.read(1048576), b''):
                        target_file.write(chunk)
                target.chmod(member.mode & 0o777)
                count += 1
    temporary.rename(destination)
    report['source'] = {'commit': prefix.removeprefix('vllm-'), 'archive_sha256': source['sha256'], 'files': count, 'root': str(destination), 'runtime_source_unchanged': True, 'nonruntime_symlinks_omitted': 4}
    common = (destination / 'requirements/common.txt').read_text()
    report['vllm_fastapi_requirement'] = next(line.split('#')[0].strip() for line in common.splitlines() if line.startswith('fastapi'))
    plugin = ROOT / args['artifacts']['native'][0]['path']
    with zipfile.ZipFile(plugin) as package:
        metadata = package.read(next(name for name in package.namelist() if name.endswith('.dist-info/METADATA'))).decode()
        report['plugin_fastapi_requirement'] = next(line for line in metadata.splitlines() if line.startswith('Requires-Dist: fastapi'))
        assert "__device_type__ = 'A5'" in package.read('vllm_ascend/_build_info.py').decode()
    report['runtime_paths'] = {path: Path(path).exists() for path in ['/usr/local/Ascend/nnal', '/usr/local/Ascend/nnal/atb/set_env.sh', '/usr/local/Ascend/nnal/atb/latest', '/usr/local/Ascend/atb/latest', '/usr/local/Ascend/cann-9.2.2/nnal', '/usr/local/Ascend/driver/lib64/driver/libascend_hal.so']}
    report['phase'] = 'install-local-build-tools'
    save()
    environment = {k:v for k,v in os.environ.items() if not k.startswith('PIP_')}
    environment.update({'HTTP_PROXY': proxy, 'HTTPS_PROXY': proxy, 'http_proxy': proxy, 'https_proxy': proxy, 'PIP_CONFIG_FILE': os.devnull, 'PIP_CACHE_DIR': str(ROOT / 'pip-cache'), 'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'TORCH_DEVICE_BACKEND_AUTOLOAD': '0'})
    command = [str(ENV / 'bin/python'), '-I', '-B', '-m', 'pip', 'install', '--only-binary=:all:', '--index-url', 'https://mirrors.huaweicloud.com/repository/pypi/simple', '--trusted-host', 'mirrors.huaweicloud.com', '--timeout', '40', '--retries', '1', '--constraint', str(ROOT / 'framework-constraints.txt'), '--report', str(ROOT / 'engine-build-tools-1-report.json'), 'cmake>=3.26.1,<4', 'ninja', 'packaging>=24.2', 'setuptools==77.0.3', 'setuptools-scm>=8', 'setuptools-rust>=1.9', 'wheel', 'jinja2', 'pybind11']
    with (ROOT / 'engine-build-tools-1.log').open('wb') as handle:
        process = subprocess.run(command, env=environment, stdout=handle, stderr=subprocess.STDOUT, timeout=600)
    report['build_tools_pip_exit_code'] = process.returncode
    assert process.returncode == 0
    report['phase'] = 'finished'
    report['status'] = 'LOCAL_ENGINE_PREREQUISITES_PREPARED'
except Exception as error:
    report['error_class'] = type(error).__name__
    report['http_status'] = getattr(error, 'code', None)
    if isinstance(error, subprocess.TimeoutExpired):
        report['timeout_seconds'] = error.timeout
save()
print(json.dumps(report))
raise SystemExit(0 if report['status'] == 'LOCAL_ENGINE_PREREQUISITES_PREPARED' else 1)
