# Copyright (c) 2026 TileXR Project.
# Stage a verified source archive locally on both nodes and prepare engine build prerequisites.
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
TASK = 'glm52-prefill-local-engine-prepare'

def launcher(code):
    return 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(code, 9)).decode()) + ')))'

def main():
    previous = json.loads((BASE / 'glm52-prefill-local-mirror-framework-1.json').read_text())
    assert previous['status'] == 'PASS' and {h['port'] for h in previous['hosts']} == {31815,31414}
    receipt = BASE / (TASK + '-1-receipt.json')
    assert not receipt.exists(), 'inspect earlier engine preparation before replay'
    source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(source).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(source).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time()}))
    result = {'task_id': TASK, 'kernel_launch_requested': False, 'status': 'FAIL', 'phase': 'fetch-pinned-vllm-source'}
    statefile = BASE / (TASK + '-1.json')
    statefile.write_text(json.dumps(result))
    try:
        artifacts = json.loads(Path(__file__).with_name('engine_artifacts.json').read_text())
        entry = artifacts['source']
        body = bytearray()
        deadline = time.monotonic() + 360
        with urllib.request.urlopen(entry['url'], context=ssl._create_unverified_context(), timeout=60) as response:
            while len(body) <= entry['bytes']:
                assert time.monotonic() < deadline, 'source download deadline'
                chunk = response.read(min(1048576, entry['bytes'] + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
        assert len(body) == entry['bytes'] and hashlib.sha256(body).hexdigest() == entry['sha256']
        manifest = (BASE / 'glm52-route-modelscope_api.metadata').read_bytes()
        assert hashlib.sha256(manifest).hexdigest() == '59a7f5081d976ade82d339b288acdd25047c37e8f5406c0266e13efdaf3ce4f3'
        probe = next(e for e in json.loads(manifest)['Data']['Files'] if e.get('Path') == 'rot.safetensors')
        url = 'https://modelscope.cn/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/resolve/' + probe['Revision'] + '/' + urllib.parse.quote(probe['Path'])
        args = {'artifacts': artifacts, 'model_probe_url': url}
        receiver = launcher(Path(__file__).with_name('receive_local_engine.py').read_bytes())
        worker = launcher(Path(__file__).with_name('prepare_local_engine_remote.py').read_bytes())
        assert len(worker) + len(json.dumps(args)) + 1100 < 8000
        result['phase'] = 'prepare-two-local-engine-runtimes'
        statefile.write_text(json.dumps(result))
        def run(port):
            report = {'port': port, 'status': 'FAIL'}
            ssh = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3', '-i', settings['KEY'], '-p', str(port), settings['HOST']]
            try:
                transfer = subprocess.run(ssh + ['python3 -c ' + shlex.quote(receiver) + ' ' + shlex.quote(json.dumps(entry))], input=body, capture_output=True, timeout=180)
                (BASE / (TASK + '-1-' + str(port) + '-transfer.stderr')).write_bytes(transfer.stderr)
                report['source_transfer_exit_code'] = transfer.returncode
                assert transfer.returncode == 0
                report['source_transfer'] = json.loads(transfer.stdout)
                assert report['source_transfer']['verified']
                process = subprocess.run(ssh + ['python3 -c ' + shlex.quote(worker) + ' ' + shlex.quote(json.dumps(args))], capture_output=True, text=True, timeout=3000)
                (BASE / (TASK + '-1-' + str(port) + '.stdout')).write_text(process.stdout)
                (BASE / (TASK + '-1-' + str(port) + '.stderr')).write_text(process.stderr)
                report['ssh_exit_code'] = process.returncode
                try:
                    report['result'] = json.loads(process.stdout)
                except ValueError:
                    report['result'] = {'status': 'UNKNOWN'}
                if process.returncode == 0 and report['result'].get('status') == 'LOCAL_ENGINE_PREREQUISITES_PREPARED':
                    report['status'] = 'PASS'
            except Exception as error:
                report['error_class'] = type(error).__name__
            (BASE / (TASK + '-1-' + str(port) + '.json')).write_text(json.dumps(report))
            return report
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            result['hosts'] = list(pool.map(run, [31815,31414]))
        if all(host['status'] == 'PASS' for host in result['hosts']):
            result['status'] = 'PASS'
            result['phase'] = 'finished'
    except Exception as error:
        result['error_class'] = type(error).__name__
        result['http_status'] = getattr(error, 'code', None)
    statefile.write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if result['status'] == 'PASS' else 1
if __name__ == '__main__':
    raise SystemExit(main())
