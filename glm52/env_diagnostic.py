# Copyright (c) 2026 TileXR Project.
# Retrieve bounded venv failure evidence while the independent weight download remains active.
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
    p = BASE / 'glm52-prefill-prepare-download-2-remote.stderr'
    if p.is_file():
        errors = [line for line in p.read_bytes()[-12000:].decode(errors='replace').splitlines()
                  if any(word in line.lower() for word in ['error', 'traceback', 'exception', 'failed', 'ensurepip'])]
        result['saved_stderr_bytes'] = p.stat().st_size
        result['selected_errors'] = [re.sub(r'https?://\S+', '<url>', line)[:300] for line in errors[-6:]]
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
    code = Path(__file__).with_name('env_diagnostic_remote.py').read_bytes()
    launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(code, 9)).decode()) + ')))'
    process = subprocess.run(['ssh', '-T', '-n', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-i', settings['KEY'], '-p', '31815', settings['HOST'], 'python3 -c ' + shlex.quote(launcher)], capture_output=True, text=True, timeout=60)
    (BASE / 'glm52-env-diagnostic-1.stderr').write_text(process.stderr)
    result['remote'] = json.loads(process.stdout) if process.returncode == 0 else {'status': 'UNKNOWN', 'ssh_exit_code': process.returncode}
    (BASE / 'glm52-env-diagnostic-1.json').write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if process.returncode == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
