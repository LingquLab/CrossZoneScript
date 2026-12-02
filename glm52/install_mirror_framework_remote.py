# Copyright (c) 2026 TileXR Project.
# Install pinned local framework wheels using exact Huawei mirror URLs; no NPU APIs.
import hashlib
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import time
import urllib.request

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
ENV = ROOT / 'env'
wheels = json.loads(sys.argv[1])
assert len(wheels) == 4
if len(sys.argv) < 3 or sys.argv[2] != '--fresh-node':
    previous = json.loads((ROOT / 'framework-2.json').read_text())
    assert previous['status'] == 'FAIL' and previous.get('phase') == 'verify-download-route' and previous.get('artifacts') == []
    previous_receipt = json.loads((ROOT / 'framework-2-receipt.json').read_text())
    assert not Path('/proc', str(previous_receipt['pid'])).exists(), 'previous local worker still present'
receipt = ROOT / 'mirror-framework-1-receipt.json'
assert not receipt.exists(), 'inspect prior mirror installation before replay'
receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time(), 'kernel_launch_requested': False}))
report = {'status': 'FAIL', 'phase': 'download-pinned-local-wheels', 'kernel_launch_requested': False, 'runtime_import_tested': False, 'artifacts': [], 'core_installed': False, 'environment': str(ENV)}
state_path = ROOT / 'mirror-framework-1.json'
def save():
    state_path.write_text(json.dumps(report))
def digest_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(8388608), b''):
            digest.update(chunk)
    return digest.hexdigest()
proxy = 'http://proxyuk.huawei.com:8080'
os.environ['NO_PROXY'] = ''
os.environ['no_proxy'] = ''
opener = urllib.request.build_opener(urllib.request.ProxyHandler({'http': proxy, 'https': proxy}), urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
environment = {k:v for k,v in os.environ.items() if not k.startswith('PIP_')}
environment.update({'HTTP_PROXY': proxy, 'HTTPS_PROXY': proxy, 'http_proxy': proxy, 'https_proxy': proxy, 'PIP_CONFIG_FILE': os.devnull, 'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'PIP_CACHE_DIR': str(ROOT / 'pip-cache')})
try:
    deadline = time.monotonic() + 1800
    paths = []
    save()
    for entry in wheels:
        assert entry['url'].startswith('https://files.pythonhosted.org/packages/')
        url = 'https://mirrors.huaweicloud.com/repository/pypi/packages/' + entry['url'].split('/packages/', 1)[1]
        target = ROOT / 'packages' / Path(entry['path']).name
        target.parent.mkdir(exist_ok=True)
        report['phase'] = 'download-' + entry['package']
        if target.exists():
            assert target.stat().st_size == entry['bytes'] and digest_file(target) == entry['sha256']
        else:
            partial = target.with_name(target.name + '.mirror-1.partial')
            digest = hashlib.sha256()
            count = 0
            last_save = time.monotonic()
            report['active_download'] = {'package': entry['package'], 'bytes': 0, 'expected_bytes': entry['bytes']}
            save()
            with opener.open(url, timeout=45) as response, partial.open('xb') as handle:
                report['active_download'].update({'http_status': response.status, 'content_length': response.headers.get('Content-Length'), 'content_range': response.headers.get('Content-Range')})
                while count <= entry['bytes']:
                    assert time.monotonic() < deadline, 'bounded framework download deadline'
                    chunk = response.read(min(1048576, entry['bytes'] + 1 - count))
                    if not chunk:
                        break
                    handle.write(chunk)
                    count += len(chunk)
                    digest.update(chunk)
                    if time.monotonic() - last_save > 5:
                        report['active_download']['bytes'] = count
                        save()
                        last_save = time.monotonic()
            report['active_download'].update({'bytes': count, 'observed_sha256': digest.hexdigest()})
            save()
            assert count == entry['bytes'] and digest.hexdigest() == entry['sha256'], 'wheel integrity mismatch'
            partial.replace(target)
        paths.append(str(target))
        report['artifacts'].append({'package': entry['package'], 'bytes': entry['bytes'], 'sha256': entry['sha256'], 'verified': True})
        report.pop('active_download', None)
        save()
    report['phase'] = 'install-four-local-core-wheels'
    save()
    command = [str(ENV / 'bin/python'), '-I', '-B', '-m', 'pip', 'install', '--no-deps', '--no-index'] + paths
    with (ROOT / 'mirror-framework-core-1.log').open('wb') as handle:
        process = subprocess.run(command, env=environment, stdout=handle, stderr=subprocess.STDOUT, timeout=600)
    report['core_pip_exit_code'] = process.returncode
    assert process.returncode == 0, 'core wheel installation failed'
    probe = "import importlib.metadata as m,json;ns=['torch','torch-npu','torchvision','torchaudio'];print(json.dumps({'versions':{n:m.version(n) for n in ns},'requires':[r for n in ns for r in (m.requires(n) or [])]}))"
    process = subprocess.run([str(ENV / 'bin/python'), '-I', '-B', '-c', probe], capture_output=True, text=True, timeout=30)
    assert process.returncode == 0
    metadata = json.loads(process.stdout)
    report['packages'] = metadata['versions']
    assert report['packages'] == {entry['package']:entry['version'] for entry in wheels}
    report['core_installed'] = True
    report['phase'] = 'resolve-core-dependencies'
    save()
    constraints = ROOT / 'framework-constraints.txt'
    constraints.write_text(''.join(e['package'] + '==' + e['version'] + '\n' for e in wheels))
    dependencies = ROOT / 'framework-dependencies.txt'
    dependencies.write_text('\n'.join(metadata['requires']) + '\n')
    command = [str(ENV / 'bin/python'), '-I', '-B', '-m', 'pip', 'install', '--only-binary=:all:', '--index-url', 'https://mirrors.huaweicloud.com/repository/pypi/simple', '--trusted-host', 'mirrors.huaweicloud.com', '--timeout', '40', '--retries', '1', '--constraint', str(constraints), '--report', str(ROOT / 'mirror-framework-dependencies-report-1.json'), '-r', str(dependencies)]
    with (ROOT / 'mirror-framework-dependencies-1.log').open('wb') as handle:
        process = subprocess.run(command, env=environment, stdout=handle, stderr=subprocess.STDOUT, timeout=1200)
    report['dependency_pip_exit_code'] = process.returncode
    assert process.returncode == 0, 'framework dependency installation failed'
    report['phase'] = 'verify-core-dependencies'
    process = subprocess.run([str(ENV / 'bin/python'), '-I', '-B', '-m', 'pip', 'check'], capture_output=True, text=True, timeout=45)
    report['pip_check_exit_code'] = process.returncode
    assert process.returncode == 0
    report['phase'] = 'finished'
    report['status'] = 'LOCAL_FRAMEWORK_INSTALLED'
except Exception as error:
    report['error_class'] = type(error).__name__
    report['http_status'] = getattr(error, 'code', None)
    reason = getattr(error, 'reason', error)
    match = re.search(r'tunnel connection failed:\s*(\d{3})', str(reason), re.I)
    report['connection_error'] = {'reason_class': type(reason).__name__, 'errno': getattr(reason, 'errno', None), 'tunnel_status': int(match[1]) if match else None}
    if isinstance(error, subprocess.TimeoutExpired):
        report['timeout_seconds'] = error.timeout
save()
print(json.dumps(report))
raise SystemExit(0 if report['status'] == 'LOCAL_FRAMEWORK_INSTALLED' else 1)
