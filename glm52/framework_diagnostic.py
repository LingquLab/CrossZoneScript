# Copyright (c) 2026 TileXR Project.
# Read retained framework attempt 3 failure and current independent download progress.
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
    result = {'read_only': True, 'kernel_launch_requested': False}
    p = BASE / 'glm52-prefill-framework-base-3.json'
    if p.is_file():
        assert p.stat().st_size < 40000
        saved = json.loads(p.read_text())
        result['framework_result'] = {k: saved[k] for k in ['task_id', 'iteration', 'ssh_exit_code', 'installation'] if k in saved}
    p = BASE / 'glm52-prefill-framework-base-3.stderr'
    if p.is_file():
        saved = p.read_bytes()[-12000:].decode(errors='replace')
        result['controller_stderr_bytes'] = p.stat().st_size
        result['controller_error_classes'] = [name for name in ['TimeoutExpired', 'AssertionError', 'PermissionError', 'FileNotFoundError', 'ModuleNotFoundError'] if name in saved]
    p = BASE / 'glm52-prefill-download-weights-2.json'
    if p.is_file():
        assert p.stat().st_size < 30000
        result['download_progress'] = json.loads(p.read_text())
    source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(source).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(source).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    code = Path(__file__).with_name('framework_diagnostic_remote.py').read_bytes()
    launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(code, 9)).decode()) + ')))'
    process = subprocess.run(['ssh', '-T', '-n', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-i', settings['KEY'], '-p', '31815', settings['HOST'], 'python3 -c ' + shlex.quote(launcher)], capture_output=True, text=True, timeout=90)
    (BASE / 'glm52-framework-diagnostic-2.stderr').write_text(process.stderr)
    result['remote'] = json.loads(process.stdout) if process.returncode == 0 else {'status': 'UNKNOWN', 'ssh_exit_code': process.returncode}
    (BASE / 'glm52-framework-diagnostic-2.json').write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if process.returncode == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
