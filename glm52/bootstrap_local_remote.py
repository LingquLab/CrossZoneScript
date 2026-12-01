# Copyright (c) 2026 TileXR Project.
# Create an isolated local runtime without reading or changing the active shared environment.
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
ENV = ROOT / 'env'
mounts = []
for line in Path('/proc/self/mountinfo').read_text().splitlines():
    fields = line.split()
    mounts.append((fields[4], fields[fields.index('-') + 1]))
selected = max((m for m in mounts if str(ROOT) == m[0] or str(ROOT).startswith(m[0].rstrip('/') + '/')), key=lambda m:len(m[0]))
assert selected[1] not in ['nfs', 'nfs4', 'cifs'], 'runtime path must be local storage'
ROOT.mkdir(parents=True, exist_ok=True)
receipt = ROOT / 'bootstrap-1-receipt.json'
assert not receipt.exists() and not ENV.exists(), 'inspect existing local runtime before replay'
receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time()}))
report = {'status': 'FAIL', 'kernel_launch_requested': False, 'root': str(ROOT), 'environment': str(ENV), 'filesystem_type': selected[1]}
try:
    started = time.monotonic()
    report['phase'] = 'create-local-venv'
    with (ROOT / 'bootstrap-1.log').open('wb') as handle:
        process = subprocess.run([sys.executable, '-I', '-B', '-m', 'venv', '--copies', str(ENV)], stdout=handle, stderr=subprocess.STDOUT, timeout=150)
    report['venv_exit_code'] = process.returncode
    assert process.returncode == 0, 'local venv setup failed'
    config = (ENV / 'pyvenv.cfg').read_text()
    assert 'include-system-site-packages = false' in config
    report['phase'] = 'verify-local-pip'
    process = subprocess.run([str(ENV / 'bin/python'), '-I', '-B', '-m', 'pip', '--version'], capture_output=True, text=True, timeout=60)
    report['pip_exit_code'] = process.returncode
    assert process.returncode == 0
    report['pip_version'] = process.stdout.strip()[:200]
    report['elapsed_seconds'] = round(time.monotonic() - started, 3)
    report['phase'] = 'finished'
    report['status'] = 'LOCAL_RUNTIME_BOOTSTRAPPED'
except Exception as error:
    report['error_class'] = type(error).__name__
    if isinstance(error, subprocess.TimeoutExpired):
        report['timeout_seconds'] = error.timeout
(ROOT / 'bootstrap-1.json').write_text(json.dumps(report))
print(json.dumps(report))
raise SystemExit(0 if report['status'] == 'LOCAL_RUNTIME_BOOTSTRAPPED' else 1)
