# Copyright (c) 2026 TileXR Project.
# Install checksum-pinned AArch64 framework wheels into the authorized isolated GLM environment.
import importlib.metadata
import json
import os
import hashlib
import re
import sys
from pathlib import Path
import subprocess
import time

ROOT = Path('/home/ma-user/work/GLM')
ENV = ROOT / 'envs/glm52-v030'
WORK = ROOT / '.deployment-f0e03742'
assert (ENV / 'pyvenv.cfg').is_file() and 'include-system-site-packages = false' in (ENV / 'pyvenv.cfg').read_text()
assert not (WORK / 'framework-base-1-receipt.json').exists(), 'earlier installation receipt appeared; inspect first'
previous = json.loads((WORK / 'framework-base-4.json').read_text())
assert previous.get('status') == 'FAIL' and previous.get('initial_pip_exit_code') == 0 and previous.get('pip_exit_code') == 1, 'unexpected earlier installation effects'
previous_receipt = json.loads((WORK / 'framework-base-4-receipt.json').read_text())
assert not Path('/proc', str(previous_receipt['pid'])).exists(), 'earlier framework controller still present'
receipt = WORK / 'framework-base-5-receipt.json'
assert not receipt.exists(), 'inspect the existing framework installation before replay'
receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time(), 'kernel_launch_requested': False}))
wheels = json.loads(sys.argv[1])
assert len(wheels) == 4 and {e['package'] for e in wheels} == {'torch', 'torch-npu', 'torchvision', 'torchaudio'}
requirements = ''
for entry in wheels:
    path = ROOT / entry['path']
    assert path.parent == ROOT / 'packages' and path.is_file()
    assert path.stat().st_size == entry['bytes'] and hashlib.sha256(path.read_bytes()).hexdigest() == entry['sha256']
    requirements += str(path) + ' --hash=sha256:' + entry['sha256'] + '\n'
req = WORK / 'framework-base-pinned.txt'
req.write_text(requirements)
log = WORK / 'framework-base-5.log'
environment = {k: v for k, v in os.environ.items() if not k.startswith('PIP_')}
environment.update({'HTTP_PROXY': 'http://proxyuk.huawei.com:8080', 'HTTPS_PROXY': 'http://proxyuk.huawei.com:8080', 'PIP_CONFIG_FILE': os.devnull, 'PIP_DISABLE_PIP_VERSION_CHECK': '1'})
report = {'status': 'FAIL', 'kernel_launch_requested': False, 'environment': str(ENV), 'pip_log': str(log), 'runtime_import_tested': False}
def active_bootstrap():
    found = []
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit() or int(proc.name) == os.getpid():
            continue
        try:
            args = (proc / 'cmdline').read_bytes().replace(bytes([0]), b' ').decode(errors='replace')
            fields = (proc / 'stat').read_text().rpartition(') ')[2].split()
            if fields[0] != 'Z' and str(ENV) in args and any(word in args for word in ['ensurepip', 'venv', 'pip']):
                found.append(int(proc.name))
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            pass
    return found


try:
    old_log = WORK / 'framework-base-4.log'
    if old_log.is_file():
        text = old_log.read_text(errors='replace')[-4000:]
        report['prior_pip_errors'] = [re.sub(r'https?://\S+', '<url>', line)[:250] for line in text.splitlines() if len(line) < 500 and ('ERROR:' in line or '503' in line)][:4]
    report['installation_source'] = 'four SHA256-verified local wheels; no package index'
    report['bootstrap_pids_at_start'] = active_bootstrap()
    wait_until = time.monotonic() + 180
    while active_bootstrap():
        assert time.monotonic() < wait_until, 'existing environment bootstrap still active'
        time.sleep(2)
    report['phase'] = 'install-pinned-framework'
    command = [str(ENV / 'bin/python'), '-I', '-B', '-m', 'pip', 'install', '--no-deps', '--require-hashes', '--only-binary=:all:', '--no-index', '-r', str(req)]
    with log.open('wb') as handle:
        process = subprocess.run(command, env=environment, stdout=handle, stderr=subprocess.STDOUT, timeout=1200)
    report['pip_exit_code'] = process.returncode
    assert process.returncode == 0, 'framework base installation failed'
    report['phase'] = 'verify-package-metadata'
    probe = "import importlib.metadata,json;print(json.dumps({name:importlib.metadata.version(name) for name in ['torch','torch-npu','torchvision','torchaudio']}))"
    process = subprocess.run([str(ENV / 'bin/python'), '-c', probe], capture_output=True, text=True, timeout=20)
    assert process.returncode == 0
    report['packages'] = json.loads(process.stdout)
    assert report['packages'] == {'torch': '2.10.0', 'torch-npu': '2.10.0.post7', 'torchvision': '0.25.0', 'torchaudio': '2.10.0'}
    report['phase'] = 'finished'
    report['status'] = 'FRAMEWORK_BASE_INSTALLED'
except Exception as error:
    report['error_class'] = type(error).__name__
    if isinstance(error, subprocess.TimeoutExpired):
        report['timeout_seconds'] = error.timeout
(WORK / 'framework-base-5.json').write_text(json.dumps(report))
print('GLM_FRAMEWORK_JSON=' + json.dumps(report))
raise SystemExit(0 if report['status'] == 'FRAMEWORK_BASE_INSTALLED' else 1)
