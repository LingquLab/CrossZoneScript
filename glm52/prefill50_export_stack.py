import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

BASE = Path(tempfile.gettempdir()) / 'tilexr-validation-f0e03742'
source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
assert hashlib.sha256(source).hexdigest() == '4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'
settings = {t.id: ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name) and t.id in ('HOST', 'KEY')}
remote = Path(__file__).with_name('prefill50_export_stack_remote.py').read_text()
compile(remote, 'remote', 'exec')


def inspect(pair):
    port, rank = pair
    command = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20', '-i', settings['KEY'], '-p', str(port), settings['HOST'], 'python3 - ' + str(rank)]
    p = subprocess.run(command, input=remote, capture_output=True, text=True, timeout=100)
    (BASE / ('prefill50-export-stack1-' + str(port) + '.stderr')).write_text(p.stderr)
    result = {'port': port, 'exit': p.returncode}
    if p.returncode == 0:
        result['result'] = json.loads(p.stdout)
    return result


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    result = {'hosts': list(pool.map(inspect, [(31414, 0), (30138, 1)]))}
(BASE / 'glm52-prefill50-export-stack-1.json').write_text(json.dumps(result))
assert all(row['exit'] == 0 for row in result['hosts']), 'saved export stack diagnostic has host failures'
output = json.dumps(result)
assert len(output.encode()) < 30000
print(output)
