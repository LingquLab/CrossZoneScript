# Copyright (c) 2026 TileXR Project.
# Prepare pinned source and inspect dependencies without modifying the Python environment.
import ast
import base64
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import zlib

from source_check import BASE, CONTROLLER_SHA


def main():
    result = {'task_id': 'glm52-prefill-source-recovery', 'kernel_launch_requested': False}
    source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(source).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(source).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    for name in ['glm52-source-preparation-1.json', 'glm52-prefill-framework-base-5.json', 'glm52-prefill-download-weights-2.json']:
        p = BASE / name
        if p.is_file():
            assert p.stat().st_size < 40000
            result[name] = json.loads(p.read_text())
    p = BASE / 'glm52-source-preparation-1.stderr'
    if p.is_file():
        text = p.read_bytes()[-16000:].decode(errors='replace')
        result['source_stderr_bytes'] = p.stat().st_size
        result['source_error_classes'] = [name for name in ['AssertionError', 'FileExistsError', 'PermissionError', 'TimeoutExpired', 'FileNotFoundError', 'JSONDecodeError'] if name in text]
    source_code = Path(__file__).with_name('prepare_sources_remote.py').read_bytes()
    source_launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(source_code, 9)).decode()) + ')))'
    worker_sha = hashlib.sha256(source_launcher.encode()).hexdigest()
    code = Path(__file__).with_name('source_recovery_remote.py').read_bytes()
    launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(code, 9)).decode()) + ')))'
    process = subprocess.run(['ssh', '-T', '-n', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-i', settings['KEY'], '-p', '31815', settings['HOST'], 'python3 -c ' + shlex.quote(launcher) + ' ' + shlex.quote(worker_sha)], capture_output=True, text=True, timeout=90)
    (BASE / 'glm52-source-recovery-1.stderr').write_text(process.stderr)
    result['remote'] = json.loads(process.stdout) if process.returncode == 0 else {'status': 'UNKNOWN', 'ssh_exit_code': process.returncode}
    (BASE / 'glm52-source-recovery-1.json').write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if process.returncode == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
