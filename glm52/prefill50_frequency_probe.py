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
candidate = Path(__file__).with_name('prefill50_frequency_lookup.py').read_text()
remote = 'candidate_source=' + repr(candidate) + '\n' + Path(__file__).with_name('prefill50_frequency_probe_remote.py').read_text()
compile(remote, 'remote', 'exec')


def inspect(port):
    command = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20', '-i', settings['KEY'], '-p', str(port), settings['HOST'], 'python3 -']
    p = subprocess.run(command, input=remote, capture_output=True, text=True, timeout=60)
    (BASE / ('prefill50-frequency-probe1-' + str(port) + '.stderr')).write_text(p.stderr)
    result = {'port': port, 'exit': p.returncode}
    if p.returncode == 0:
        result['result'] = json.loads(p.stdout)
    return result


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    result = {'hosts': list(pool.map(inspect, [31414, 30138]))}
(BASE / 'glm52-prefill50-frequency-probe-1.json').write_text(json.dumps(result))
assert all(row['exit'] == 0 and row['result']['status'] == 'PASS' for row in result['hosts']), 'saved frequency lookup probe has host failures'
print(json.dumps(result))
