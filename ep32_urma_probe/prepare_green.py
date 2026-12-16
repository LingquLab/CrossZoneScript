"""CPU-only build of the EP32 URMA comparison on the four original hosts."""
import base64
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ep16_smoke'))
from auth import run_jump

revision = '75e09b844c59f304e5becfd04eda1f6b29910449'
folder = Path(__file__).parent
check = '''import json
from pathlib import Path
p=Path('/dev/shm/ep32-urma-prepare-4abdd6b8-v1')
print(json.dumps(dict(stage_exists=p.exists(),result_exists=(p/'result.json').exists())))
'''
prior = json.loads(run_jump('python3 -', input_data=check.encode(), timeout=30))
assert not prior['stage_exists'], 'Prior preparation state exists; inspect saved receipts before retry'
clone = Path(tempfile.mkdtemp(prefix='ep32-urma-'))
r = subprocess.run(['git', '-c', 'core.autocrlf=false', 'clone', '--depth', '1', '--branch',
                    'feat/ep32-mem-destination-probe',
                    'https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git', str(clone)],
                   capture_output=True, timeout=120)
assert r.returncode == 0, 'Pinned URMA source clone failed'
assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=clone, text=True).strip() == revision
archive = subprocess.check_output(['git', '-c', 'core.autocrlf=false', '-c', 'core.eol=lf',
                                   'archive', '--format=tar', revision], cwd=clone)
with tarfile.open(fileobj=io.BytesIO(archive)) as source:
    assert b'\r' not in source.extractfile('tests/ep32_urma_probe/compile.sh').read()
remote = (folder / 'prepare_jump.py').read_text().replace(
    '__NODE64__', base64.b64encode((folder / 'prepare_node.py').read_bytes()).decode()).replace(
    '__REVISION__', revision)
# Keep the SSH command short: Windows Git SSH can truncate long quoted argv.
# The public archive and remote script both travel on standard input.
assert remote.count('source = sys.stdin.buffer.read()') == 1
remote = remote.replace('source = sys.stdin.buffer.read()',
                        'source = base64.b64decode(' + repr(base64.b64encode(archive).decode()) + ')')
compile(remote, 'prepare_jump', 'exec')
record = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=880))
destination = Path('D:/project/moegaMoePod/benchMark测试/ep32-urmaprobe-20261216')
destination.mkdir(parents=True, exist_ok=True)
(destination / 'prepare.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
compact = dict(record)
compact['nodes'] = [{k: v for k, v in row.items() if k != 'source_sha256'} for row in record['nodes']]
compact['evidence_saved'] = str(destination / 'prepare.json')
print(json.dumps(compact))
sys.exit(0 if record['all_prepared'] else 1)
