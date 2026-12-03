"""Build the same published candidate on both nodes without launching NPU work."""
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

BASE = Path(tempfile.gettempdir()) / 'tilexr-validation-f0e03742'
FILES = Path(__file__).resolve().parent
completed = json.loads((BASE / 'prefill50-allgather-comparison-1/status.json').read_text())
assert completed['status'] == 'PASS' and len(completed['stages']) == 4
assert all(row['status'] == 'PASS' for row in completed['stages'])
bootstrap = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
assert hashlib.sha256(bootstrap).hexdigest() == '4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'
settings = {target.id: ast.literal_eval(node.value) for node in ast.parse(bootstrap).body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY')}
bundle = json.loads((FILES / 'prefill50_template_cache_candidate.json').read_text())
remote = 'candidate_bundle=' + repr(bundle) + '\n' + (FILES / 'prefill50_template_cache_build_remote.py').read_text()
compile(remote, 'template_cache_build', 'exec')

def build(port):
    process = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20', '-i', settings['KEY'], '-p', str(port), settings['HOST'], 'python3 -'], input=remote, capture_output=True, text=True, timeout=1260)
    (BASE / ('prefill50-template-cache-build-' + str(port) + '.stdout')).write_text(process.stdout)
    (BASE / ('prefill50-template-cache-build-' + str(port) + '.stderr')).write_text(process.stderr)
    row = {'port': port, 'exit': process.returncode}
    if process.returncode == 0:
        row['result'] = json.loads(process.stdout)
    return row

with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    hosts = list(pool.map(build, (31414, 30138)))
result = {'kernel_launch': False, 'candidate_revision': bundle['candidate_revision'], 'hosts': hosts}
(BASE / 'glm52-prefill50-template-cache-build-1.json').write_text(json.dumps(result))
assert all(row['exit'] == 0 and row['result']['status'] == 'PASS' for row in hosts), 'Candidate build failed; inspect retained evidence before retry'
print(json.dumps(result))
