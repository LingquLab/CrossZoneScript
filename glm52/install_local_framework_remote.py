# Copyright (c) 2026 TileXR Project.
# Download pinned framework wheels into local storage through the task-owned loopback proxy.
import hashlib
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import time
import urllib.request

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
ENV = ROOT / 'env'
args = json.loads(sys.argv[1])
port = args['proxy_port']
assert port == 49352
bootstrap = json.loads((ROOT / 'bootstrap-1.json').read_text())
assert bootstrap['status'] == 'LOCAL_RUNTIME_BOOTSTRAPPED'
receipt = ROOT / 'framework-1-receipt.json'
assert not receipt.exists(), 'inspect existing local framework attempt before replay'
receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time(), 'kernel_launch_requested': False}))
report = {'status': 'FAIL', 'kernel_launch_requested': False, 'runtime_import_tested': False, 'phase': 'verify-download-route', 'artifacts': [], 'environment': str(ENV)}
proxy = 'http://127.0.0.1:' + str(port)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({'http': proxy, 'https': proxy}), urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
try:
    with opener.open('https://pypi.org/pypi/pip/24.0/json', timeout=20) as response:
        metadata = json.loads(response.read(2000000))
        assert metadata['info']['version'] == '24.0'
    report['proxy_route_status'] = 'PASS'
    (ROOT / 'framework-1.json').write_text(json.dumps(report))
    deadline = time.monotonic() + 1800
    wheel_paths = []
    for entry in args['wheels']:
        assert entry['url'].startswith('https://files.pythonhosted.org/packages/')
        target = ROOT / 'packages' / Path(entry['path']).name
        target.parent.mkdir(exist_ok=True)
        report['phase'] = 'download-' + entry['package']
        if target.is_file():
            assert target.stat().st_size == entry['bytes'] and hashlib.sha256(target.read_bytes()).hexdigest() == entry['sha256']
        else:
            partial = target.with_name(target.name + '.download-1.partial')
            digest = hashlib.sha256()
            count = 0
            with opener.open(entry['url'], timeout=45) as response, partial.open('xb') as handle:
                while count <= entry['bytes']:
                    assert time.monotonic() < deadline, 'bounded framework download deadline'
                    chunk = response.read(min(1048576, entry['bytes'] + 1 - count))
                    if not chunk:
                        break
                    handle.write(chunk)
                    count += len(chunk)
                    digest.update(chunk)
            assert count == entry['bytes'] and digest.hexdigest() == entry['sha256'], 'wheel checksum mismatch'
            partial.replace(target)
        wheel_paths.append(str(target))
        report['artifacts'].append({'package': entry['package'], 'bytes': entry['bytes'], 'sha256': entry['sha256'], 'verified': True})
        (ROOT / 'framework-1.json').write_text(json.dumps(report))
    report['phase'] = 'install-local-framework-and-dependencies'
    (ROOT / 'framework-1.json').write_text(json.dumps(report))
    constraints = ROOT / 'framework-constraints.txt'
    constraints.write_text(''.join(entry['package'] + '==' + entry['version'] + '\n' for entry in args['wheels']))
    environment = {k:v for k,v in os.environ.items() if not k.startswith('PIP_')}
    environment.update({'HTTP_PROXY': proxy, 'HTTPS_PROXY': proxy, 'http_proxy': proxy, 'https_proxy': proxy, 'PIP_CONFIG_FILE': os.devnull, 'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'PIP_CACHE_DIR': str(ROOT / 'pip-cache')})
    command = [str(ENV / 'bin/python'), '-I', '-B', '-m', 'pip', 'install', '--only-binary=:all:', '--index-url', 'https://pypi.org/simple', '--trusted-host', 'pypi.org', '--trusted-host', 'files.pythonhosted.org', '--timeout', '45', '--retries', '1', '--constraint', str(constraints), '--report', str(ROOT / 'framework-pip-report-1.json')] + wheel_paths
    with (ROOT / 'framework-install-1.log').open('wb') as handle:
        process = subprocess.run(command, env=environment, stdout=handle, stderr=subprocess.STDOUT, timeout=1500)
    report['pip_exit_code'] = process.returncode
    assert process.returncode == 0, 'local framework dependency installation failed'
    report['phase'] = 'verify-package-metadata'
    probe = "import importlib.metadata,json;print(json.dumps({n:importlib.metadata.version(n) for n in ['torch','torch-npu','torchvision','torchaudio']}))"
    process = subprocess.run([str(ENV / 'bin/python'), '-I', '-B', '-c', probe], capture_output=True, text=True, timeout=30)
    assert process.returncode == 0
    report['packages'] = json.loads(process.stdout)
    assert report['packages'] == {entry['package']:entry['version'] for entry in args['wheels']}
    process = subprocess.run([str(ENV / 'bin/python'), '-I', '-B', '-m', 'pip', 'check'], capture_output=True, text=True, timeout=45)
    report['pip_check_exit_code'] = process.returncode
    assert process.returncode == 0, 'framework dependency check failed'
    report['phase'] = 'finished'
    report['status'] = 'LOCAL_FRAMEWORK_INSTALLED'
except Exception as error:
    report['error_class'] = type(error).__name__
    report['http_status'] = getattr(error, 'code', None)
    if isinstance(error, subprocess.TimeoutExpired):
        report['timeout_seconds'] = error.timeout
(ROOT / 'framework-1.json').write_text(json.dumps(report))
print(json.dumps(report))
raise SystemExit(0 if report['status'] == 'LOCAL_FRAMEWORK_INSTALLED' else 1)
