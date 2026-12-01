# Copyright (c) 2026 TileXR Project.
# Probe native and Windows-mediated weight streaming while preparing the shared virtual environment.
import ast
import base64
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shlex
import ssl
import subprocess
import time
import urllib.parse
import urllib.request
import zlib

from source_check import BASE, CONTROLLER_SHA

TASK = 'glm52-prefill-prepare-download'
ITERATION = 2


def main():
    assert not (BASE / (TASK + '-1-receipt.json')).exists(), 'earlier receipt appeared; inspect before continuing'
    receipt = BASE / (TASK + '-2-receipt.json')
    assert not receipt.exists(), 'inspect existing task receipt before replay'
    code = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(code).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    receipt.write_text(json.dumps({'task_id': TASK, 'iteration': ITERATION, 'pid': os.getpid(), 'started_unix': time.time()}))
    ssh = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-i', settings['KEY'], '-p', '31815', settings['HOST']]

    def remote(script, body=None, timeout=150):
        encoded = base64.b64encode(zlib.compress(script.encode(), 9)).decode()
        launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(encoded) + ')))'
        process = subprocess.run(ssh + ['python3 -c ' + shlex.quote(launcher)], input=body, capture_output=True, timeout=timeout)
        (BASE / (TASK + '-2-remote.stderr')).write_bytes(process.stderr)
        if process.returncode:
            return {'status': 'UNKNOWN', 'ssh_exit_code': process.returncode}
        return json.loads(process.stdout)

    def windows():
        result = {'kernel_launch_requested': False, 'status': 'FAIL'}
        try:
            manifest = json.loads((BASE / 'glm52-route-modelscope_api.metadata').read_bytes())
            entry = min((e for e in manifest['Data']['Files'] if e.get('Type') == 'blob' and e['Path'].endswith('.safetensors') and e['Size'] > 16777216), key=lambda e: e['Size'])
            result['range_file'] = entry['Path']
            url = 'https://modelscope.cn/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/resolve/' + entry['Revision'] + '/' + urllib.parse.quote(entry['Path'])
            started = time.monotonic()
            with urllib.request.urlopen(urllib.request.Request(url, headers={'Range': 'bytes=0-16777215'}), context=ssl._create_unverified_context(), timeout=40) as response:
                result.update({'http_status': response.status, 'content_range': response.headers.get('Content-Range')})
                body = response.read(16777217)
            assert len(body) == 16777216 and result['http_status'] == 206 and result['content_range'] == 'bytes 0-16777215/' + str(entry['Size'])
            result['download_seconds'] = round(time.monotonic() - started, 3)
            digest = hashlib.sha256(body).hexdigest()
            receiver = "import hashlib,json,pathlib,sys;p=pathlib.Path('/home/ma-user/work/GLM/.deployment-f0e03742/windows-weight-range-2.bin');data=sys.stdin.buffer.read(16777217);assert len(data)==16777216 and hashlib.sha256(data).hexdigest()==" + repr(digest) + ";p.write_bytes(data);print(json.dumps({'verified':True,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}))"
            started = time.monotonic()
            result['transfer'] = remote(receiver, body, 90)
            result['upload_seconds'] = round(time.monotonic() - started, 3)
            assert result['transfer'].get('verified') is True
            result['status'] = 'PASS'
        except Exception as error:
            result.update({'error_class': type(error).__name__, 'http_status': getattr(error, 'code', result.get('http_status'))})
        return result

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        native = pool.submit(remote, Path(__file__).with_name('prepare_remote.py').read_text())
        relay = pool.submit(windows)
        result = {'task_id': TASK, 'iteration': ITERATION, 'kernel_launch_requested': False, 'native': native.result(), 'windows': relay.result()}
    (BASE / (TASK + '-2.json')).write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if result['native'].get('status') == 'PREPARED' and (result['native'].get('native_range_status') == 'PASS' or result['windows'].get('status') == 'PASS') else 1


if __name__ == '__main__':
    raise SystemExit(main())
