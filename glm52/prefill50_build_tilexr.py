"""Coordinate the two green builds using the pinned, adjacent source file."""
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile


def main():
    base = Path(tempfile.gettempdir()) / 'tilexr-validation-f0e03742'
    controller = (base / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(controller).hexdigest() == '4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'
    settings = {target.id: ast.literal_eval(node.value)
                for node in ast.parse(controller).body if isinstance(node, ast.Assign)
                for target in node.targets
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY')}
    remote = Path(__file__).with_name('prefill50_build_tilexr_remote.py').read_bytes()
    compile(remote, 'tilexr-build-remote', 'exec')
    previous = json.loads((base / 'glm52-prefill50-build-tilexr-1.json').read_text())
    assert previous['status'] == 'FAIL' and len(previous['builds']) == 2
    assert all(any('PermissionError' in line and '/driver/kernel/inc' in line
                   for line in row.get('error_lines', [])) for row in previous['builds'])

    def call(port, action):
        command = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
                   '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20',
                   '-i', settings['KEY'], '-p', str(port), settings['HOST'],
                   'python3 - ' + action]
        process = subprocess.run(command, input=remote, capture_output=True, timeout=2800)
        (base / f'prefill50-build-tilexr-2-{port}-{action}.stdout').write_bytes(process.stdout)
        (base / f'prefill50-build-tilexr-2-{port}-{action}.stderr').write_bytes(process.stderr)
        result = dict(port=port, action=action, exit=process.returncode)
        if process.returncode == 0:
            result['result'] = json.loads(process.stdout)
        else:
            lines = process.stderr.decode(errors='replace').splitlines()
            result['error_lines'] = [line[:500] for line in lines
                                     if 'Error' in line or 'Exception' in line][-3:]
        return result

    stage = previous['stage']
    result = dict(stage=stage, builds=[], kernel_launch=False)
    if all(row['exit'] == 0 and row['result']['status'] == 'STAGED' for row in stage):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            result['builds'] = list(pool.map(lambda port: call(port, 'build2'), [31414, 30138]))
    result['status'] = 'PASS' if len(result['builds']) == 2 and all(
        row['exit'] == 0 and row['result']['status'] == 'PASS' for row in result['builds']) else 'FAIL'
    output = json.dumps(result)
    assert len(output.encode()) < 40000
    (base / 'glm52-prefill50-build-tilexr-2.json').write_text(output)
    print(output)
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
