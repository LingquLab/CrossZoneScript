"""Inspect missing AICPU intervals from preserved read-only task data."""
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

base = Path(tempfile.gettempdir()) / 'tilexr-validation-f0e03742'
source = (base / 'profile50_0b522264_controller_v1.py').read_bytes()
assert hashlib.sha256(source).hexdigest() == '4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'
settings = {target.id: ast.literal_eval(node.value) for node in ast.parse(source).body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY')}
remote = Path(__file__).with_name('prefill50_aicpu_rank_extents_remote.py').read_text()
compile(remote, 'remote_rank_extents', 'exec')
window_read = "from pathlib import Path\nprint((Path('/home/ma-user/.cache/glm52-prefill-f0e03742/prefill50-20261202-1/baseline-20261203-3')/'validated-request-windows-1.json').read_text())\n"
window_process = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-i', settings['KEY'], '-p', '31414', settings['HOST'], 'python3 -'], input=window_read, capture_output=True, text=True, timeout=30)
assert window_process.returncode == 0, 'Read-only validated window transfer failed'
windows = json.loads(window_process.stdout)
assert set(windows) == {'node0', 'node1'} and all(len(rows) == 50 for rows in windows.values())
remote = 'task_windows=' + repr(windows) + '\n' + remote
def inspect(port):
    process = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20', '-i', settings['KEY'], '-p', str(port), settings['HOST'], 'python3 -'], input=remote, capture_output=True, text=True, timeout=170)
    (base / ('prefill50-aicpu-rank-extents-' + str(port) + '.stdout')).write_text(process.stdout)
    (base / ('prefill50-aicpu-rank-extents-' + str(port) + '.stderr')).write_text(process.stderr)
    result = {'port': port, 'exit': process.returncode}
    if process.returncode == 0:
        result['result'] = json.loads(process.stdout)
    return result
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    hosts = list(pool.map(inspect, (31414, 30138)))
result = {'read_only': True, 'kernel_launch': False, 'hosts': hosts}
(base / 'glm52-prefill50-aicpu-rank-extents-1.json').write_text(json.dumps(result))
assert all(row['exit'] == 0 and row['result']['read_only'] for row in hosts), 'Rank extent inspection failed; inspect preserved state'
output=json.dumps(result)
assert len(output.encode()) < 24000
print(output)
