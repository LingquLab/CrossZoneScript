"""Restore pinned core packages on the two current prefill nodes."""
import ast
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shlex
import subprocess

from source_check import BASE, CONTROLLER_SHA


def main():
    source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(source).hexdigest() == CONTROLLER_SHA
    settings = {t.id: ast.literal_eval(n.value) for n in ast.parse(source).body
                if isinstance(n, ast.Assign) for t in n.targets
                if isinstance(t, ast.Name) and t.id in ('HOST', 'KEY')}
    source_dir = Path(__file__).parent
    wheels = (source_dir / 'framework_wheels.json').read_text()
    script = (source_dir / 'install_mirror_framework_remote.py').read_bytes()

    def install(port):
        cmd = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
               '-o', 'ConnectTimeout=20', '-o', 'ServerAliveInterval=20',
               '-i', settings['KEY'], '-p', str(port), settings['HOST'],
               'test -x ~/.cache/glm52-prefill-f0e03742/env/bin/pip && python3 - '
               + shlex.quote(wheels) + ' --fresh-node']
        p = subprocess.run(cmd, input=script, capture_output=True, timeout=3900)
        (BASE / f'prefill50-core-{port}.stderr').write_bytes(p.stderr)
        result = json.loads(p.stdout) if p.stdout.strip() else {}
        return dict(port=port, exit=p.returncode, result=result)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(install, (31414, 30138)))
    report = dict(hosts=results, status='PASS' if all(h['exit']==0 and
                  h['result'].get('status')=='LOCAL_FRAMEWORK_INSTALLED' for h in results) else 'FAIL')
    (BASE / 'prefill50-core-1.json').write_text(json.dumps(report))
    print(json.dumps(report))


if __name__ == '__main__':
    main()
