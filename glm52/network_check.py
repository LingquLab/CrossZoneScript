# Copyright (c) 2026 TileXR Project.
# Verify the authorized shared GLM directory and compare Windows/Linux download routes.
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
from network_remote import collect

TASK = 'glm52-prefill-shared-network'
SHARED = '/home/ma-user/work/GLM/.deployment-f0e03742'


def main():
    receipt = BASE / (TASK + '-1-receipt.json')
    assert not receipt.exists(), 'inspect this receipt before replay'
    code = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(code).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time(), 'task_id': TASK}))

    def remote(port, script, timeout=90):
        encoded = base64.b64encode(zlib.compress(script.encode(), 9)).decode()
        launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(encoded) + ')))'
        command = 'python3 -c ' + shlex.quote(launcher)
        process = subprocess.run(
            ['ssh', '-T', '-n', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
             '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10',
             '-i', settings['KEY'], '-p', str(port), settings['HOST'], command],
            capture_output=True, text=True, timeout=timeout)
        (BASE / (TASK + '-' + str(port) + '.stderr')).write_text(process.stderr)
        if process.returncode:
            return {'port': port, 'status': 'UNKNOWN', 'ssh_exit_code': process.returncode}
        return {'port': port, 'result': json.loads(process.stdout)}

    marker_name = 'shared-marker-' + str(time.time_ns()) + '.json'
    marker = "import hashlib,json,pathlib;p=pathlib.Path(" + repr(SHARED) + ");p.mkdir(parents=True,exist_ok=True);f=p/" + repr(marker_name) + ";payload={'task':'glm52-prefill','session':'f0e03742-61af-4968-8255-dd9e999ca12e'};expected=json.dumps(payload,sort_keys=True).encode();f.write_bytes(expected) if not f.exists() else None;assert f.read_bytes()==expected;print(json.dumps({'shared_marker_sha256':hashlib.sha256(expected).hexdigest(),'path':str(p)}))"
    anchor = remote(31815, marker)
    peer_code = "import hashlib,json,pathlib;f=pathlib.Path(" + repr(SHARED + '/' + marker_name) + ");print(json.dumps({'marker_exists':f.is_file(),'shared_marker_sha256':hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else None}))"
    peer = remote(31414, peer_code)
    matched = 'result' in anchor and 'result' in peer and peer['result'].get('marker_exists') and anchor['result']['shared_marker_sha256'] == peer['result']['shared_marker_sha256']
    script = Path(__file__).with_name('network_remote.py').read_text()
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        windows = pool.submit(collect, BASE / 'glm52-network')
        checks = [pool.submit(remote, port, script) for port in (31815, 31414)]
        hosts = [future.result() for future in checks]
        local = windows.result()
    result = {'task_id': TASK, 'kernel_launch_requested': False, 'shared_path': SHARED,
              'shared_marker_matched': bool(matched), 'share_checks': [anchor, peer],
              'windows_download_routes': local, 'hosts': hosts}
    (BASE / (TASK + '-1.json')).write_text(json.dumps(result))
    output = json.dumps(result)
    assert len(output.encode()) < 20000
    print(output)
    return 0 if matched and all('result' in host for host in hosts) else 1


if __name__ == '__main__':
    raise SystemExit(main())
