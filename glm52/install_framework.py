# Copyright (c) 2026 TileXR Project.
# Run an isolated framework installation and report retained download progress without replaying it.
import ast
import base64
import hashlib
import json
import os
import ssl
import time
import urllib.request
from pathlib import Path
import shlex
import subprocess
import zlib

from source_check import BASE, CONTROLLER_SHA

TASK = 'glm52-prefill-framework-base'
ITERATION = 5


def main():
    receipt = BASE / (TASK + '-5-receipt.json')
    assert not receipt.exists(), 'inspect prior framework attempt 5 before replay'
    receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time()}))
    result = {'task_id': TASK, 'iteration': ITERATION, 'kernel_launch_requested': False}
    for name in ['glm52-prefill-prepare-download-2.json', 'glm52-prefill-download-weights-2.json']:
        p = BASE / name
        if p.is_file():
            try:
                assert p.stat().st_size < 40000
                result[name] = json.loads(p.read_text())
            except (ValueError, OSError):
                result[name] = {'status': 'READ_INCOMPLETE'}
    previous_errors = BASE / 'glm52-prefill-prepare-download-2-remote.stderr'
    if previous_errors.is_file():
        saved = previous_errors.read_text(errors='replace')[-16000:]
        result['prior_venv_timeout_reported'] = 'TimeoutExpired' in saved or 'timed out' in saved
    source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(source).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(source).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    wheels = json.loads(Path(__file__).with_name('framework_wheels.json').read_text())
    receiver = Path(__file__).with_name('receive_package.py').read_bytes()
    receive_launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(receiver, 9)).decode()) + ')))'
    result['wheel_transfers'] = []
    result['phase'] = 'stage-framework-wheels'
    try:
        for artifact in wheels:
            assert artifact['bytes'] < 268435456 and artifact['url'].startswith('https://files.pythonhosted.org/packages/')
            body = bytearray()
            deadline = time.monotonic() + 600
            with urllib.request.urlopen(artifact['url'], context=ssl._create_unverified_context(), timeout=60) as response:
                while len(body) <= artifact['bytes']:
                    assert time.monotonic() < deadline, 'framework wheel download deadline'
                    block = response.read(min(1048576, artifact['bytes'] + 1 - len(body)))
                    if not block:
                        break
                    body.extend(block)
            assert len(body) == artifact['bytes'] and hashlib.sha256(body).hexdigest() == artifact['sha256'], 'wheel integrity mismatch'
            remote_command = 'python3 -c ' + shlex.quote(receive_launcher) + ' ' + shlex.quote(json.dumps(artifact))
            transfer = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-i', settings['KEY'], '-p', '31815', settings['HOST'], remote_command], input=body, capture_output=True, timeout=240)
            (BASE / (TASK + '-5-transfer.stderr')).write_bytes(transfer.stderr)
            assert transfer.returncode == 0, 'framework wheel transfer failed; inspect saved evidence'
            result['wheel_transfers'].append(json.loads(transfer.stdout))
            (BASE / (TASK + '-5.json')).write_text(json.dumps(result))
    except Exception as error:
        result.update({'status': 'FAIL', 'error_class': type(error).__name__, 'http_status': getattr(error, 'code', None)})
        (BASE / (TASK + '-5.json')).write_text(json.dumps(result))
        print(json.dumps(result))
        return 1
    code = Path(__file__).with_name('install_framework_remote.py').read_bytes()
    launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(code, 9)).decode()) + ')))'
    command = ['ssh', '-T', '-n', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3', '-i', settings['KEY'], '-p', '31815', settings['HOST'], 'python3 -c ' + shlex.quote(launcher) + ' ' + shlex.quote(json.dumps(wheels))]
    process = subprocess.run(command, capture_output=True, text=True, timeout=2250)
    (BASE / (TASK + '-5.stdout')).write_text(process.stdout)
    (BASE / (TASK + '-5.stderr')).write_text(process.stderr)
    marker = 'GLM_FRAMEWORK_JSON='
    offset = process.stdout.rfind(marker)
    result['ssh_exit_code'] = process.returncode
    if offset >= 0:
        result['installation'] = json.JSONDecoder().raw_decode(process.stdout[offset + len(marker):])[0]
    else:
        result['installation'] = {'status': 'UNKNOWN', 'reason': 'inspect retained task receipts before retry'}
    progress = BASE / 'glm52-prefill-download-weights-2.json'
    if progress.is_file():
        try:
            assert progress.stat().st_size < 40000
            result['glm52-prefill-download-weights-2.json'] = json.loads(progress.read_text())
        except (ValueError, OSError):
            result['glm52-prefill-download-weights-2.json'] = {'status': 'READ_INCOMPLETE'}
    (BASE / (TASK + '-5.json')).write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if process.returncode == 0 and result['installation'].get('status') == 'FRAMEWORK_BASE_INSTALLED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
