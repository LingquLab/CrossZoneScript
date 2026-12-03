"""Build the user-selected arbitrary-grain benchmark on both staged native nodes."""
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
settings = {target.id: ast.literal_eval(node.value) for node in ast.parse(source).body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY')}
stage = json.loads((BASE / 'benchmark-opt-source-stage-1.json').read_text())
assert all(row['exit'] == 0 and row['result']['status'] == 'STAGED' for row in stage['hosts'])
remote = Path(__file__).with_name('benchmark_opt_build_remote.py').read_text()
compile(remote, 'benchmark_opt_build', 'exec')

def build(port):
    process = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20', '-i', settings['KEY'], '-p', str(port), settings['HOST'], 'python3 -'], input=remote, capture_output=True, text=True, timeout=1150)
    (BASE / ('benchmark-opt-build-1-' + str(port) + '.stdout')).write_text(process.stdout)
    (BASE / ('benchmark-opt-build-1-' + str(port) + '.stderr')).write_text(process.stderr)
    row = {'port': port, 'exit': process.returncode}
    if process.returncode == 0:
        row['result'] = json.loads(process.stdout)
    return row

with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    hosts = list(pool.map(build, (31414, 30138)))
result = {'kernel_launch': False, 'variant': 'arbitrary-grain-20260916', 'ranks': 16, 'input_bytes_per_rank': 100663296, 'p2p_bytes_per_peer': 6291456, 'hosts': hosts}
(BASE / 'benchmark-opt-build-1.json').write_text(json.dumps(result))
assert all(row['exit'] == 0 and row['result']['status'] == 'PASS' for row in hosts), 'Benchmark build failed; inspect saved evidence before retry'
output = json.dumps(result)
assert len(output.encode()) < 22000
print(output)
