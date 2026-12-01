# Copyright (c) 2026 TileXR Project.
# Run scoped SSH metadata checks; retain receipts and raw command output in the green task cache.
import ast
import base64
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import time
import zlib

BASE = Path(tempfile.gettempdir()) / 'tilexr-validation-f0e03742'
TASK = 'glm52-prefill-source-check-git'
ITERATION = 1
CONTROLLER_SHA = '4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'


def main():
    code = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest() == CONTROLLER_SHA
    constants = {}
    for statement in ast.parse(code).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    constants[target.id] = ast.literal_eval(statement.value)
    remote = Path(__file__).with_name('sources_remote.py').read_bytes()
    compile(remote, 'glm52-source-check', 'exec')
    encoded = base64.b64encode(zlib.compress(remote, 9)).decode()
    launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(encoded) + ')))'
    command = 'python3 -c ' + shlex.quote(launcher)
    receipt = BASE / 'glm52-prefill-source-check-2-receipt.json'
    assert not receipt.exists(), 'inspect existing receipt rather than replaying this iteration'
    receipt.write_text(json.dumps({'task_id': TASK, 'iteration': ITERATION, 'pid': os.getpid(),
                                   'started_unix': time.time(), 'kernel_launch_requested': False}))

    def inspect(port):
        prefix = BASE / ('glm52-source-check-2-' + str(port))
        try:
            process = subprocess.run(
                ['ssh', '-T', '-n', '-o', 'StrictHostKeyChecking=no', '-o', 'BatchMode=yes',
                 '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=10', '-i', constants['KEY'],
                 '-p', str(port), constants['HOST'], command],
                capture_output=True, text=True, timeout=180)
            prefix.with_suffix('.stdout').write_text(process.stdout)
            prefix.with_suffix('.stderr').write_text(process.stderr)
            if process.returncode:
                return {'port': port, 'status': 'UNKNOWN', 'ssh_exit_code': process.returncode}
            return {'port': port, 'result': json.loads(process.stdout)}
        except Exception as error:
            return {'port': port, 'status': 'UNKNOWN', 'error_class': type(error).__name__}

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(inspect, [31815, 31414]))
    complete = all('result' in host for host in hosts)
    result = {'task_id': TASK, 'iteration': ITERATION, 'status': 'OBSERVED' if complete else 'INCOMPLETE',
              'read_only_host_checks': True, 'kernel_launch_requested': False, 'hosts': hosts}
    (BASE / 'glm52-prefill-source-check-2.json').write_text(json.dumps(result))
    output = json.dumps(result)
    assert len(output.encode()) < 40000
    print(output)
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
