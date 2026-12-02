"""Prepare text profile wheel metadata in green on the prepared node."""
import ast
import hashlib
import json
from pathlib import Path
import subprocess

from source_check import BASE, CONTROLLER_SHA


def main():
    controller = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(controller).hexdigest() == CONTROLLER_SHA
    settings = {target.id: ast.literal_eval(node.value)
                for node in ast.parse(controller).body if isinstance(node, ast.Assign)
                for target in node.targets
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY')}
    code = Path(__file__).with_name('prefill50_profile_wheels_remote.py').read_bytes()
    command = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
               '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20',
               '-i', settings['KEY'], '-p', '31414', settings['HOST'], 'python3 -']
    process = subprocess.run(command, input=code, capture_output=True, timeout=1800)
    (BASE / 'prefill50-profile-wheels-1.stderr').write_bytes(process.stderr)
    report = dict(port=31414, exit=process.returncode)
    if process.stdout.strip():
        try:
            report['result'] = json.loads(process.stdout)
        except ValueError:
            report['output_error'] = 'Invalid JSON'
    (BASE / 'prefill50-profile-wheels-1.json').write_text(json.dumps(report))
    print(json.dumps(report))


if __name__ == '__main__':
    main()
