import ast
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

BASE = Path(tempfile.gettempdir()) / 'tilexr-validation-f0e03742'
source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
assert hashlib.sha256(source).hexdigest() == '4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'
settings = {t.id: ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name) and t.id in ('HOST', 'KEY')}
remote = Path(__file__).with_name('prefill50_hccl_rootinfo_remote.py').read_text()
compile(remote, 'remote', 'exec')
command = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20', '-i', settings['KEY'], '-p', '31414', settings['HOST'], 'python3 -']
p = subprocess.run(command, input=remote, capture_output=True, text=True, timeout=260)
(BASE / 'prefill50-hccl-rootinfo1.stderr').write_text(p.stderr)
(BASE / 'prefill50-hccl-rootinfo1.stdout').write_text(p.stdout)
result = {'port': 31414, 'exit': p.returncode}
if p.returncode == 0:
    result['result'] = json.loads(p.stdout)
(BASE / 'glm52-prefill50-hccl-rootinfo-probe-1.json').write_text(json.dumps(result))
assert p.returncode == 0, 'Root-info diagnostic did not complete; inspect saved task state'
print(json.dumps(result))
