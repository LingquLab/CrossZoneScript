"""CPU-only build of the EP32 URMA comparison on the four original hosts."""
import base64
import io
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ep16_smoke'))
from auth import run_jump

revision = '75e09b844c59f304e5becfd04eda1f6b29910449'
folder = Path(__file__).parent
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
compile(remote, 'prepare_jump', 'exec')
wrapper = 'import base64;exec(base64.b64decode(' + repr(base64.b64encode(remote.encode()).decode()) + '))'
command = 'python3 -c ' + shlex.quote(wrapper)
assert len(command) < 24000
record = json.loads(run_jump(command, input_data=archive, timeout=880))
destination = Path('D:/project/moegaMoePod/benchMark测试/ep32-urmaprobe-20261216')
destination.mkdir(parents=True, exist_ok=True)
(destination / 'prepare.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
compact = dict(record)
compact['nodes'] = [{k: v for k, v in row.items() if k != 'source_sha256'} for row in record['nodes']]
compact['evidence_saved'] = str(destination / 'prepare.json')
print(json.dumps(compact))
sys.exit(0 if record['all_prepared'] else 1)
