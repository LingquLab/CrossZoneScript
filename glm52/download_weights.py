# Copyright (c) 2026 TileXR Project.
# Download a pinned public checkpoint through bounded Windows caches into verified shared files.
import ast
import base64
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import shutil
import ssl
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import zlib

from source_check import BASE, CONTROLLER_SHA

TASK = 'glm52-prefill-download-weights'
ITERATION = 2
MANIFEST_SHA = '59a7f5081d976ade82d339b288acdd25047c37e8f5406c0266e13efdaf3ce4f3'
MODEL = '/home/ma-user/work/GLM/models/GLM-5.2-w4a4c8-mxfp4'


def main():
    proof_path = BASE / 'glm52-prefill-prepare-download-2.json'
    if not proof_path.is_file():
        print(json.dumps({'task_id': TASK, 'status': 'BLOCKED', 'reason': 'prepare-download result not yet available', 'kernel_launch_requested': False}))
        return 3
    proof = json.loads(proof_path.read_text())
    assert proof['task_id'] == 'glm52-prefill-prepare-download' and proof['iteration'] == 2 and proof['kernel_launch_requested'] is False
    if proof.get('windows', {}).get('status') != 'PASS':
        print(json.dumps({'task_id': TASK, 'status': 'BLOCKED', 'reason': 'Windows transfer prerequisite not passed', 'kernel_launch_requested': False}))
        return 3
    assert not (BASE / (TASK + '-1-receipt.json')).exists(), 'earlier weight download receipt appeared; inspect first'
    receipt = BASE / (TASK + '-2-receipt.json')
    assert not receipt.exists(), 'inspect existing download task rather than replay'
    manifest = (BASE / 'glm52-route-modelscope_api.metadata').read_bytes()
    assert hashlib.sha256(manifest).hexdigest() == MANIFEST_SHA
    entries = [e for e in json.loads(manifest)['Data']['Files'] if e.get('Type') == 'blob']
    for e in entries:
        path = PurePosixPath(e['Path'])
        assert not path.is_absolute() and '..' not in path.parts
        assert len(e['Revision']) == 40 and len(e['Sha256']) == 64 and e['Size'] > 0
    code = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest() == CONTROLLER_SHA
    settings = {}
    for node in ast.parse(code).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(node.value)
    ssh = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3', '-i', settings['KEY'], '-p', '31815', settings['HOST']]
    cache = BASE / 'glm52-weight-cache-2'
    cache.mkdir(exist_ok=True)
    largest = sorted((e['Size'] for e in entries), reverse=True)[:2]
    assert shutil.disk_usage(cache).free > sum(largest) + 8 * 2**30, 'insufficient bounded relay cache space'
    started = time.time()
    deadline = time.monotonic() + 7200
    receipt.write_text(json.dumps({'task_id': TASK, 'iteration': ITERATION, 'pid': os.getpid(), 'started_unix': started, 'deadline_unix': started + 7200, 'manifest_sha256': MANIFEST_SHA, 'kernel_launch_requested': False}))
    state = {'task_id': TASK, 'iteration': ITERATION, 'status': 'RUNNING', 'kernel_launch_requested': False, 'expected_files': len(entries), 'expected_bytes': sum(e['Size'] for e in entries), 'verified_files': 0, 'verified_bytes': 0, 'active': {}, 'failures': []}
    lock = threading.Lock()
    stopped = threading.Event()
    statefile = BASE / (TASK + '-2.json')

    def save():
        state['updated_unix'] = time.time()
        temp = statefile.with_suffix('.tmp')
        temp.write_text(json.dumps(state))
        for attempt in range(20):
            try:
                temp.replace(statefile)
                return
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(.05)

    def command(script, args=()):
        encoded = base64.b64encode(zlib.compress(script.encode(), 9)).decode()
        launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(encoded) + ')))'
        return ssh + ['python3 -c ' + shlex.quote(launcher) + ' ' + shlex.join(args)]

    catalog = "import hashlib,json,pathlib;r=pathlib.Path(" + repr(MODEL) + ");d=json.loads((r/'deployment-source-manifest.json').read_text());verified=[]\nfor e in d['Data']['Files']:\n if e.get('Type')!='blob':continue\n p=r/e['Path']\n if p.is_file():\n  h=hashlib.sha256()\n  with p.open('rb') as f:\n   for b in iter(lambda:f.read(8388608),b''):h.update(b)\n  assert p.stat().st_size==e['Size'] and h.hexdigest()==e['Sha256'].lower()\n  verified.append(e['Path'])\nprint(json.dumps(verified))"
    observed = subprocess.run(command(catalog), capture_output=True, timeout=300)
    assert observed.returncode == 0, 'existing model artifact verification failed'
    existing = set(json.loads(observed.stdout))
    state['verified_files'] = len(existing)
    state['verified_bytes'] = sum(e['Size'] for e in entries if e['Path'] in existing)
    save()
    receiver = Path(__file__).with_name('receive_artifact.py').read_text()

    def download(entry):
        name = entry['Path']
        if stopped.is_set():
            return
        path = cache / (hashlib.sha256(name.encode()).hexdigest() + '.partial')
        try:
            assert not path.exists(), 'inspect retained partial cache before retry'
            with lock:
                state['active'][name] = {'phase': 'DOWNLOAD', 'bytes': 0}
                save()
            url = 'https://modelscope.cn/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/resolve/' + entry['Revision'] + '/' + urllib.parse.quote(name)
            digest = hashlib.sha256()
            count = 0
            last_update = time.monotonic()
            with urllib.request.urlopen(url, context=ssl._create_unverified_context(), timeout=45) as response, path.open('xb') as target:
                while True:
                    if time.monotonic() > deadline or stopped.is_set():
                        raise TimeoutError('download stopped at bounded task deadline')
                    block = response.read(min(4 * 1024 * 1024, entry['Size'] + 1 - count))
                    if not block:
                        break
                    count += len(block)
                    assert count <= entry['Size'], 'download exceeds manifest size'
                    digest.update(block)
                    target.write(block)
                    if time.monotonic() - last_update > 5:
                        with lock:
                            state['active'][name]['bytes'] = count
                            save()
                        last_update = time.monotonic()
            assert count == entry['Size'] and digest.hexdigest() == entry['Sha256'].lower(), 'download integrity mismatch'
            with lock:
                state['active'][name] = {'phase': 'UPLOAD', 'bytes': count}
                save()
            remaining = deadline - time.monotonic()
            assert remaining > 0, 'task deadline before artifact transfer'
            with path.open('rb') as source:
                process = subprocess.run(command(receiver, [json.dumps(entry)]), stdin=source, capture_output=True, timeout=min(900, remaining))
            (cache / (path.stem + '.stderr')).write_bytes(process.stderr)
            assert process.returncode == 0, 'artifact transfer failed; preserve partial evidence'
            accepted = json.loads(process.stdout)
            assert accepted['verified'] and accepted['sha256'] == entry['Sha256'].lower()
            path.unlink()
            with lock:
                state['verified_files'] += 1
                state['verified_bytes'] += entry['Size']
                state['active'].pop(name, None)
                save()
        except Exception as error:
            stopped.set()
            with lock:
                state['failures'].append({'name': name, 'error_class': type(error).__name__, 'http_status': getattr(error, 'code', None)})
                state['active'].pop(name, None)
                save()

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(download, [e for e in entries if e['Path'] not in existing]))
    state['status'] = 'PASS' if state['verified_files'] == len(entries) and not state['failures'] else 'PARTIAL'
    state['elapsed_seconds'] = round(time.time() - started, 1)
    save()
    print(json.dumps(state))
    return 0 if state['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
