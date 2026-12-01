# Copyright (c) 2026 TileXR Project.
# Stage pinned A5 inference artifacts while framework setup and model transfer run independently.
import ast
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import ssl
import subprocess
import time
import urllib.request
import zipfile
import zlib

from source_check import BASE, CONTROLLER_SHA

TASK = 'glm52-prefill-stage-packages'
ARTIFACTS = [
    {'path': 'packages/vllm_ascend-0.30.0-cp311-cp311-manylinux_2_34_aarch64.whl',
     'url': 'https://mirrors.huaweicloud.com/ascend/repos/pypi/variant/vllm-ascend/vllm_ascend-0.30.0-cp311-cp311-manylinux_2_34_aarch64-950.whl',
     'bytes': 26916704, 'sha256': 'ce7dc778fe84687eeb0886362cf26427e6e935b6501677d88caee750e63c2cd6'},
    {'path': 'sources/vllm-ced6857afa0ea7b2e3f0846a62e1394e90f15607.tar.gz',
     'url': 'https://codeload.github.com/vllm-project/vllm/tar.gz/ced6857afa0ea7b2e3f0846a62e1394e90f15607',
     'bytes': 42280608, 'sha256': '5309f930285a26629e3e49a8d022f81c0f99b2490e24fa86dddbd2cd4986dfee'},
]


def main():
    previous = json.loads((BASE / (TASK + '-1.json')).read_text())
    assert previous.get('status') == 'FAIL' and previous.get('artifacts') == [] and previous.get('error_class') == 'TimeoutError', 'inspect prior staging effects'
    receipt = BASE / (TASK + '-2-receipt.json')
    assert not receipt.exists(), 'inspect artifact staging before replay'
    code = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(code).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    receipt.write_text(json.dumps({'task_id': TASK, 'pid': os.getpid(), 'started_unix': time.time()}))
    receiver = Path(__file__).with_name('receive_package.py').read_bytes()
    launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(receiver, 9)).decode()) + ')))'
    result = {'task_id': TASK, 'kernel_launch_requested': False, 'status': 'FAIL', 'artifacts': []}
    try:
        for artifact in ARTIFACTS:
            if artifact['path'].endswith('.whl'):
                native = Path(__file__).with_name('fetch_package_remote.py').read_bytes()
                native_launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(native, 9)).decode()) + ')))'
                command = 'python3 -c ' + shlex.quote(native_launcher) + ' ' + shlex.quote(json.dumps(artifact))
                process = subprocess.run(['ssh', '-T', '-n', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-i', settings['KEY'], '-p', '31815', settings['HOST'], command], capture_output=True, timeout=450)
                (BASE / (TASK + '-2-native.stderr')).write_bytes(process.stderr)
                (BASE / (TASK + '-2-native.stdout')).write_bytes(process.stdout)
                assert process.returncode == 0, 'native package download failed; inspect saved output'
                native_result = json.loads(process.stdout)
                assert native_result['status'] == 'PASS' and native_result['sha256'] == artifact['sha256']
                result['artifacts'].append(native_result)
                (BASE / (TASK + '-2.json')).write_text(json.dumps(result))
                continue
            body = bytearray()
            deadline = time.monotonic() + 420
            with urllib.request.urlopen(artifact['url'], context=ssl._create_unverified_context(), timeout=60) as response:
                while len(body) <= artifact['bytes']:
                    assert time.monotonic() < deadline, 'source download deadline'
                    block = response.read(min(1048576, artifact['bytes'] + 1 - len(body)))
                    if not block:
                        break
                    body.extend(block)
            assert len(body) == artifact['bytes'] and hashlib.sha256(body).hexdigest() == artifact['sha256'], 'artifact integrity mismatch'
            if artifact['path'].endswith('.whl'):
                with zipfile.ZipFile(io.BytesIO(body)) as wheel:
                    build = wheel.read('vllm_ascend/_build_info.py').decode()
                    assert "__device_type__ = 'A5'" in build
                    result['wheel_device_type'] = 'A5'
            command = 'python3 -c ' + shlex.quote(launcher) + ' ' + shlex.quote(json.dumps(artifact))
            process = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-i', settings['KEY'], '-p', '31815', settings['HOST'], command], input=body, capture_output=True, timeout=180)
            (BASE / (TASK + '-transfer.stderr')).write_bytes(process.stderr)
            assert process.returncode == 0, 'package transfer failed; inspect retained evidence'
            result['artifacts'].append(json.loads(process.stdout))
            (BASE / (TASK + '-2.json')).write_text(json.dumps(result))
        result['status'] = 'PASS'
    except Exception as error:
        result.update({'error_class': type(error).__name__, 'http_status': getattr(error, 'code', None)})
    (BASE / (TASK + '-2.json')).write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
