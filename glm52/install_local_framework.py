# Copyright (c) 2026 TileXR Project.
# Own short-lived loopback-only proxy forwards while installing local frameworks on two hosts.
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

TASK = 'glm52-prefill-local-framework'

def main():
    prior = json.loads((BASE / 'glm52-prefill-local-runtime-1.json').read_text())
    assert prior['status'] == 'PASS'
    previous = json.loads((BASE / (TASK + '-1.json')).read_text())
    assert previous['status'] == 'FAIL' and all(h.get('owned_tunnel_retired') and h.get('result', {}).get('phase') == 'verify-download-route' and h.get('result', {}).get('artifacts') == [] for h in previous['hosts']), 'unexpected prior local installation effects'
    receipt = BASE / (TASK + '-2-receipt.json')
    assert not receipt.exists(), 'inspect prior local framework attempt before replay'
    source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(source).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(source).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time()}))
    code = Path(__file__).with_name('install_local_framework_remote.py').read_bytes()
    launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(code, 9)).decode()) + ')))'
    wheels = json.loads(Path(__file__).with_name('framework_wheels.json').read_text())
    def run(port):
        ssh = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3', '-i', settings['KEY'], '-p', str(port)]
        result = {'port': port, 'status': 'FAIL'}
        tunnel = None
        with (BASE / (TASK + '-2-' + str(port) + '-tunnel.stderr')).open('wb') as errors:
            try:
                tunnel = subprocess.Popen(ssh + ['-n', '-N', '-o', 'ExitOnForwardFailure=yes', '-R', '127.0.0.1:49352:proxyuk.huawei.com:8080', settings['HOST']], stdout=subprocess.DEVNULL, stderr=errors)
                time.sleep(2)
                assert tunnel.poll() is None, 'SSH proxy forward did not remain active'
                args = {'proxy_port': 49352, 'wheels': wheels}
                remote_command = 'python3 -c ' + shlex.quote(launcher) + ' ' + shlex.quote(json.dumps(args))
                process = subprocess.run(ssh + ['-n', settings['HOST'], remote_command], capture_output=True, text=True, timeout=3600)
                (BASE / (TASK + '-2-' + str(port) + '.stdout')).write_text(process.stdout)
                (BASE / (TASK + '-2-' + str(port) + '.stderr')).write_text(process.stderr)
                result['ssh_exit_code'] = process.returncode
                try:
                    result['result'] = json.loads(process.stdout)
                except ValueError:
                    result['result'] = {'status': 'UNKNOWN'}
                if process.returncode == 0 and result['result'].get('status') == 'LOCAL_FRAMEWORK_INSTALLED':
                    result['status'] = 'PASS'
            except Exception as error:
                result['error_class'] = type(error).__name__
            finally:
                if tunnel is not None and tunnel.poll() is None:
                    tunnel.terminate()
                    try:
                        tunnel.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        tunnel.kill()
                        tunnel.wait(timeout=10)
                result['owned_tunnel_retired'] = tunnel is None or tunnel.poll() is not None
        (BASE / (TASK + '-2-' + str(port) + '.json')).write_text(json.dumps(result))
        return result
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(run, [31815, 31414]))
    result = {'task_id': TASK, 'kernel_launch_requested': False, 'hosts': hosts, 'status': 'PASS' if all(h['status'] == 'PASS' for h in hosts) else 'FAIL'}
    (BASE / (TASK + '-2.json')).write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if result['status'] == 'PASS' else 1

if __name__ == '__main__':
    raise SystemExit(main())
