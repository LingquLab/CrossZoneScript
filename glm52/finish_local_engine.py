# Copyright (c) 2026 TileXR Project.
# Complete only the failed host, preserving the successful original host and failed partial.
import ast
import base64
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import time
import zlib
from source_check import BASE, CONTROLLER_SHA
TASK = 'glm52-prefill-local-engine-finish'
def launcher(path):
    code = path.read_bytes()
    return 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(code, 9)).decode()) + ')))'
def main():
    prior = json.loads((BASE / 'glm52-prefill-local-engine-prepare-1.json').read_text())
    hosts = {h['port']:h for h in prior['hosts']}
    assert hosts[31815]['status'] == 'PASS' and hosts[31414]['result']['phase'] == 'download-triton_ascend'
    receipt = BASE / (TASK + '-1-receipt.json')
    assert not receipt.exists(), 'inspect prior engine completion before replay'
    source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(source).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(source).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time()}))
    result = {'task_id': TASK, 'kernel_launch_requested': False, 'status': 'FAIL', 'original_status': prior['status'], 'phase': 'relay-verified-triton-wheel', 'completed_host_reused': 31815}
    state = BASE / (TASK + '-1.json')
    def ssh(port, command):
        return ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3', '-i', settings['KEY'], '-p', str(port), settings['HOST'], command]
    sender = receiver = None
    try:
        state.write_text(json.dumps(result))
        with (BASE / (TASK + '-sender.stderr')).open('wb') as sender_errors, (BASE / (TASK + '-receiver.stderr')).open('wb') as receiver_errors:
            sender = subprocess.Popen(ssh(31815, 'python3 -c ' + shlex.quote(launcher(Path(__file__).with_name('relay_triton_sender.py')))), stdout=subprocess.PIPE, stderr=sender_errors)
            receiver = subprocess.Popen(ssh(31414, 'python3 -c ' + shlex.quote(launcher(Path(__file__).with_name('relay_triton_receiver.py')))), stdin=sender.stdout, stdout=subprocess.PIPE, stderr=receiver_errors)
            sender.stdout.close()
            received, _ = receiver.communicate(timeout=600)
            source_exit = sender.wait(timeout=30)
            result['relay_exits'] = {'sender': source_exit, 'receiver': receiver.returncode}
            assert source_exit == 0 and receiver.returncode == 0
            result['relay'] = json.loads(received)
            assert result['relay']['verified']
        result['phase'] = 'finish-failed-host-prerequisites'
        state.write_text(json.dumps(result))
        args = {'artifacts': json.loads(Path(__file__).with_name('engine_artifacts.json').read_text())}
        command = 'python3 -c ' + shlex.quote(launcher(Path(__file__).with_name('finish_local_engine_remote.py'))) + ' ' + shlex.quote(json.dumps(args))
        process = subprocess.run(ssh(31414, command), capture_output=True, text=True, timeout=900)
        (BASE / (TASK + '-1.stdout')).write_text(process.stdout)
        (BASE / (TASK + '-1.stderr')).write_text(process.stderr)
        result['ssh_exit_code'] = process.returncode
        if process.stdout.strip():
            result['result'] = json.loads(process.stdout)
        assert process.returncode == 0 and result['result']['status'] == 'LOCAL_ENGINE_PREREQUISITES_PREPARED'
        result['status'] = 'PASS'
        result['phase'] = 'finished'
    except Exception as error:
        result['error_class'] = type(error).__name__
    finally:
        for process in [receiver,sender]:
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
    progress = BASE / 'glm52-prefill-download-weights-2.json'
    if progress.is_file():
        try:
            assert progress.stat().st_size < 40000
            observed = json.loads(progress.read_text())
            result['weight_download_progress'] = {k:observed[k] for k in ['status','verified_files','verified_bytes','active','failures','updated_unix'] if k in observed}
        except (ValueError,OSError):
            result['weight_download_progress'] = {'status':'READ_INCOMPLETE'}
    state.write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if result['status'] == 'PASS' else 1
if __name__ == '__main__':
    raise SystemExit(main())
