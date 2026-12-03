"""Inspect missing AICPU intervals from preserved read-only task data."""
import ast
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

base = Path(tempfile.gettempdir()) / 'tilexr-validation-f0e03742'
source = (base / 'profile50_0b522264_controller_v1.py').read_bytes()
assert hashlib.sha256(source).hexdigest() == '4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'
settings = {target.id: ast.literal_eval(node.value) for node in ast.parse(source).body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY')}
remote = Path(__file__).with_name('prefill50_model_comm_inspect_remote.py').read_text()
compile(remote, 'remote_model_comm', 'exec')
process = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20', '-i', settings['KEY'], '-p', '31414', settings['HOST'], 'python3 -'], input=remote, capture_output=True, text=True, timeout=180)
(base / 'prefill50-model-comm-inspect1.stdout').write_text(process.stdout)
(base / 'prefill50-model-comm-inspect1.stderr').write_text(process.stderr)
result = {'port': 31414, 'exit': process.returncode}
if process.returncode == 0:
    result['result'] = json.loads(process.stdout)
(base / 'glm52-prefill50-model-comm-inspect-1.json').write_text(json.dumps(result))
assert process.returncode == 0 and result['result']['read_only'], 'Model communication inspection failed; inspect saved output'
print(json.dumps(result))
