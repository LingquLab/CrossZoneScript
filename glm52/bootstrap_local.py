# Copyright (c) 2026 TileXR Project.
# Bootstrap per-host local Python environments while shared checkpoint transfers continue.
import ast
import base64
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import time
import zlib
from source_check import BASE, CONTROLLER_SHA

TASK = 'glm52-prefill-local-runtime'

def main():
    receipt = BASE / (TASK + '-1-receipt.json')
    assert not receipt.exists(), 'inspect existing local runtime attempt before replay'
    source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(source).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(source).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time()}))
    code = Path(__file__).with_name('bootstrap_local_remote.py').read_bytes()
    launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(code, 9)).decode()) + ')))'
    def run(port):
        process = subprocess.run(['ssh', '-T', '-n', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3', '-i', settings['KEY'], '-p', str(port), settings['HOST'], 'python3 -c ' + shlex.quote(launcher)], capture_output=True, text=True, timeout=270)
        (BASE / (TASK + '-1-' + str(port) + '.stderr')).write_text(process.stderr)
        (BASE / (TASK + '-1-' + str(port) + '.stdout')).write_text(process.stdout)
        try:
            remote = json.loads(process.stdout)
        except ValueError:
            remote = {'status': 'UNKNOWN'}
        return {'port': port, 'ssh_exit_code': process.returncode, 'result': remote}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(run, [31815, 31414]))
    result = {'task_id': TASK, 'kernel_launch_requested': False, 'hosts': hosts}
    result['status'] = 'PASS' if all(h['ssh_exit_code'] == 0 and h['result'].get('status') == 'LOCAL_RUNTIME_BOOTSTRAPPED' for h in hosts) else 'FAIL'
    (BASE / (TASK + '-1.json')).write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if result['status'] == 'PASS' else 1

if __name__ == '__main__':
    raise SystemExit(main())
