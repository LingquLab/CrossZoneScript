# Copyright (c) 2026 TileXR Project.
# Install checksum-pinned AArch64 framework wheels into the authorized isolated GLM environment.
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import time

ROOT = Path('/home/ma-user/work/GLM')
ENV = ROOT / 'envs/glm52-v030'
WORK = ROOT / '.deployment-f0e03742'
assert (ENV / 'pyvenv.cfg').is_file() and 'include-system-site-packages = false' in (ENV / 'pyvenv.cfg').read_text()
assert not (WORK / 'framework-base-1-receipt.json').exists(), 'earlier installation receipt appeared; inspect first'
previous = json.loads((WORK / 'framework-base-2.json').read_text())
assert previous.get('status') == 'FAIL' and 'initial_pip_exit_code' not in previous, 'unexpected earlier installation effects'
previous_receipt = json.loads((WORK / 'framework-base-2-receipt.json').read_text())
assert not Path('/proc', str(previous_receipt['pid'])).exists(), 'earlier framework controller still present'
receipt = WORK / 'framework-base-3-receipt.json'
assert not receipt.exists(), 'inspect the existing framework installation before replay'
receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time(), 'kernel_launch_requested': False}))
requirements = '''torch==2.10.0 --hash=sha256:3282d9febd1e4e476630a099692b44fdc214ee9bf8ee5377732d9d9dfe5712e4
torch-npu==2.10.0.post7 --hash=sha256:2e007ed9d0893ff823bf29559c12c45892b06024ff93a894516a72d5fec29e6d
torchvision==0.25.0 --hash=sha256:f49964f96644dbac2506dffe1a0a7ec0f2bf8cf7a588c3319fed26e6329ffdf3
torchaudio==2.10.0 --hash=sha256:87c841a21e82703ebd4a29170c4e60c25a2b47312dc212930087ad58965ac0c8
'''
req = WORK / 'framework-base-pinned.txt'
req.write_text(requirements)
log = WORK / 'framework-base-3.log'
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
    report['bootstrap_pids_at_start'] = active_bootstrap()
    wait_until = time.monotonic() + 180
    while active_bootstrap():
        assert time.monotonic() < wait_until, 'existing environment bootstrap still active'
        time.sleep(2)
    probe = subprocess.run([str(ENV / 'bin/python'), '-m', 'pip', '--version'], capture_output=True, text=True, timeout=30)
    report['initial_pip_exit_code'] = probe.returncode
    if probe.returncode != 0:
        with (WORK / 'ensurepip-3.log').open('wb') as handle:
            bootstrap = subprocess.run([str(ENV / 'bin/python'), '-m', 'ensurepip', '--upgrade'], stdout=handle, stderr=subprocess.STDOUT, timeout=600)
        report['ensurepip_exit_code'] = bootstrap.returncode
        assert bootstrap.returncode == 0, 'inspect ensurepip log before continuing'
    command = [str(ENV / 'bin/python'), '-m', 'pip', 'install', '--no-deps', '--require-hashes', '--only-binary=:all:', '--index-url', 'https://mirrors.huaweicloud.com/repository/pypi/simple', '--trusted-host', 'mirrors.huaweicloud.com', '--timeout', '40', '--retries', '1', '-r', str(req)]
    with log.open('wb') as handle:
        process = subprocess.run(command, env=environment, stdout=handle, stderr=subprocess.STDOUT, timeout=1200)
    report['pip_exit_code'] = process.returncode
    assert process.returncode == 0, 'framework base installation failed'
    probe = "import importlib.metadata,json;print(json.dumps({name:importlib.metadata.version(name) for name in ['torch','torch-npu','torchvision','torchaudio']}))"
    process = subprocess.run([str(ENV / 'bin/python'), '-c', probe], capture_output=True, text=True, timeout=20)
    assert process.returncode == 0
    report['packages'] = json.loads(process.stdout)
    assert report['packages'] == {'torch': '2.10.0', 'torch-npu': '2.10.0.post7', 'torchvision': '0.25.0', 'torchaudio': '2.10.0'}
    report['status'] = 'FRAMEWORK_BASE_INSTALLED'
except Exception as error:
    report['error_class'] = type(error).__name__
(WORK / 'framework-base-3.json').write_text(json.dumps(report))
print('GLM_FRAMEWORK_JSON=' + json.dumps(report))
raise SystemExit(0 if report['status'] == 'FRAMEWORK_BASE_INSTALLED' else 1)
